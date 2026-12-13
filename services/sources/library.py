"""Yüklenmiş belgeler üzerindeki işlemler: listeleme, durum, PDF dosyası, silme ve yarım kalan işlerin temizliği."""
import json
import logging
import os
import threading

from core.config import settings
from core.errors import ConflictError, NotFoundError
from core.messages import decode_message, encode_message
from db.chunk_search import delete_search_chunks
from db.legal import delete_legal_analyses_for_document
from db.documents import (
    delete_document_record,
    fail_stale_processing_documents,
    get_all_document_ids,
    get_documents_by_ids,
    list_documents,
)
from services.sources.youtube import parse_youtube_url
from services.sources.pdf import get_pdf_path, get_stored_doc_id, remove_pdf
from services.vector.qdrant import delete_document_points

logger = logging.getLogger(__name__)


def list_all_documents(session_id: str, language: str) -> list[dict]:
    """
    Oturumun belgelerini durumlarıyla, en yeni üstte döndürür; hata mesajları language dilindedir. Hazır tanıtım belgeleri
    (her dilde bir tane; shared=True, intro_language dili) sona eklenir: arayüz kendi dilindekini listeler, başka dildekini
    eski sohbetlerin kanıtları için tanır.
    """
    documents: list[dict] = [{**document, "shared": False} for document in list_documents(session_id)]
    documents += [{**document, "shared": True} for document in list_intro_documents()]
    return [_with_error_text(document, language) for document in documents]


def list_intro_documents() -> list[dict]:
    """Hazır tanıtım belgelerinin kayıtları; her kayıtta intro_language (başlıktan bulunan dil)."""
    language_by_title: dict[str, str] = {entry["title"]: language for language, entry in settings.INTRO_DOCS.items()}
    return [
        {**document, "intro_language": language_by_title[document["title"]]}
        for document in list_documents(settings.INTRO_SESSION_ID)
        if document["title"] in language_by_title and document["status"] == settings.DOC_STATUS_READY
    ]


def get_document_status(doc_id: str, session_id: str, language: str) -> dict:
    """get_document'in kullanıcıya dönen hali (tanıtım belgesi dahil): hata mesajı language dilinde."""
    return _with_error_text(get_document(doc_id, session_id, include_shared=True), language)


def _with_error_text(document: dict, language: str) -> dict:
    """
    Kullanıcıya dönecek belgeyi kurar: kayıttaki hata mesajını (anahtar ve parametreler) okunacak metne çevirir,
    YouTube belgesine video kimliğini, web belgesine sayfa adresini ekler; taranmış belgede OCR sayfalarını listeye çevirir.
    """
    shown: dict = dict(document)
    if shown["ocr_pages"] is not None:
        shown["ocr_pages"] = json.loads(shown["ocr_pages"])
    if shown["error_message"]:
        shown["error_message"] = decode_message(shown["error_message"], language)
    if shown["source_type"] == "youtube":
        shown["video_id"] = parse_youtube_url(shown["source_path_or_url"])
    elif shown["source_type"] == "web":
        shown["source_url"] = shown["source_path_or_url"]
    return shown


def get_document(doc_id: str, session_id: str, include_shared: bool = False) -> dict:
    """
    Belgenin kaydını döndürür; yoksa ya da başka oturumunsa NotFoundError. Tanıtım belgesi yalnızca include_shared açıksa
    bulunur (okuma yolları); silme ve hukuk analizi için bulunmaz.
    """
    documents: list[dict] = get_documents_by_ids([doc_id], session_id, include_shared)
    if not documents:
        raise NotFoundError("document_not_found")
    return documents[0]


def get_pdf_file(doc_id: str, session_id: str) -> tuple[str, str]:
    """
    Belgenin PDF'inin (diskteki yolu, adı) ikilisini döndürür. Belge yoksa, PDF değilse
    ya da dosya diskte yoksa (ör. başarısız belge) NotFoundError.
    """
    document: dict = get_document(doc_id, session_id, include_shared=True)
    # Yol kayıttan değil adlandırma kuralından kurulur (Windows/Linux ayracı farkı olmasın)
    pdf_path: str = get_pdf_path(doc_id)
    if document["source_type"] != "pdf" or not os.path.isfile(pdf_path):
        raise NotFoundError("pdf_not_found")
    return pdf_path, document["title"]


def delete_document(doc_id: str, session_id: str) -> None:
    """
    Oturumun belgesini siler. Yoksa NotFoundError; hâlâ işleniyorsa ConflictError (arka plan işi
    silinmiş belgeye nokta yazmasın).
    """
    document: dict = get_document(doc_id, session_id)
    if document["status"] == settings.DOC_STATUS_PROCESSING:
        raise ConflictError("document_processing")
    remove_document(document)


def remove_document(document: dict) -> None:
    """
    Belgenin verisini Qdrant noktaları, PDF dosyası, hukuk analizleri, kelime araması satırları, SQLite kaydı
    sırasıyla siler. Bir adım hata verirse sonrakiler çalışmaz; kayıt durduğu için silme yeniden denenebilir.
    """
    delete_document_points(document["doc_id"], document["qdrant_collection"])
    remove_pdf(document["doc_id"])   # başarısız belgede dosya zaten silinmiştir
    delete_legal_analyses_for_document(document["doc_id"])
    delete_search_chunks(document["doc_id"])
    delete_document_record(document["doc_id"])


def discard_failed_document(doc_id: str, written_collection: str | None) -> None:
    """
    İşlenemeyen belgenin dosyasını, kelime araması satırlarını ve yazılmış noktalarını siler; kayıt kalır. Silme
    hata verirse yalnızca log'a yazılır: kayıt durduğu için oturum temizliği yeniden siler.
    """
    # Ayrı bloklar: Qdrant'a ulaşılamaması dosyanın silinmesini engellemesin
    try:
        remove_pdf(doc_id)
    except OSError:
        logger.exception(f"Başarısız belgenin dosyası silinemedi (doc_id={doc_id})")
    try:
        delete_search_chunks(doc_id)
    except Exception:
        logger.exception(f"Başarısız belgenin kelime araması satırları silinemedi (doc_id={doc_id})")
    if written_collection:
        try:
            delete_document_points(doc_id, written_collection)
        except Exception:
            logger.exception(f"Başarısız belgenin noktaları silinemedi (doc_id={doc_id})")


def fail_interrupted_documents() -> list[str]:
    """
    Sunucu açılışında çağrılır: önceki kapanışta yarım kalan ('processing') belgeleri 'failed' yapar,
    dosyalarını siler ve kimliklerini döndürür. Noktaları start_discarding_points siler.
    """
    doc_ids: list[str] = fail_stale_processing_documents(encode_message("processing_interrupted"))
    for doc_id in doc_ids:
        discard_failed_document(doc_id, None)   # silinemeyen dosya açılışı durdurmasın
    return doc_ids


def start_discarding_points(doc_ids: list[str]) -> threading.Thread | None:
    """
    Yarım kalan belgelerin noktalarını açılışı bekletmeden (Qdrant yavaş ya da kapalı olabilir) ayrı iş
    parçacığında siler. Silinecek belge yoksa None döndürür.
    """
    if not doc_ids:
        return None
    thread = threading.Thread(target=_discard_points, args=(doc_ids,), name="stale-points", daemon=True)
    thread.start()
    return thread


def _discard_points(doc_ids: list[str]) -> None:
    """Her belgenin noktalarını bütün koleksiyonlarda yalnızca kendi kimliğiyle siler."""
    for doc_id in doc_ids:
        try:
            delete_document_points(doc_id, None)
        except Exception:
            logger.exception(f"Yarım kalan belgenin noktaları silinemedi (doc_id={doc_id})")


def find_orphan_pdfs() -> list[str]:
    """
    uploads klasöründe uygulamanın adlandırma biçiminde olup veritabanında kaydı bulunmayan dosyaların
    yollarını döndürür. Başka adlı dosyalar hiç listelenmez.
    """
    known: set[str] = get_all_document_ids()
    orphans: list[str] = []
    for entry in os.scandir(settings.UPLOAD_DIR):
        doc_id: str | None = get_stored_doc_id(entry.name)
        if entry.is_file() and doc_id and doc_id not in known:
            orphans.append(entry.path)
    return orphans


def delete_orphan_pdfs() -> int:
    """Kaydı olmayan PDF'leri siler ve sayısını döndürür. Silinemeyen dosya sonraki açılışa kalır."""
    deleted: int = 0
    for path in find_orphan_pdfs():
        try:
            os.remove(path)
            deleted += 1
        except OSError:
            logger.exception(f"Sahipsiz dosya silinemedi ({os.path.basename(path)})")
    return deleted
