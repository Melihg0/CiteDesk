"""
Tanıtım belgeleri (kullanım kılavuzu, her arayüz dilinde bir PDF): sunucu açılışında bir kez, normal yükleme akışıyla
hazırlanır ve sistem oturumuna yazılır. Bütün oturumlar bunları salt okunur görür (library.list_all_documents); yükleme
hakkı, belge parçası ve sohbetteki belge sınırı harcanmaz. Belge kimliği ortam ve dosya içeriğinden türetilir: yerel ve
canlı ortam aynı Qdrant koleksiyonlarında birbirinin noktalarına dokunmaz, dosya değişince yeni kimlikle yeniden hazırlanır.
"""
import hashlib
import logging
import os
import threading
import uuid
from functools import cache

from core.config import settings
from db.documents import list_documents
from db.sessions import create_session
from services.sources.library import remove_document
from services.sources.pdf import save_uploaded_pdf
from services.sources.pipeline import submit_source
from services.vector.qdrant import delete_document_points

logger = logging.getLogger(__name__)

_INTRO_NAMESPACE = uuid.UUID("6f1d3c52-8a4e-4f0b-9c61-2d7e5a9b3f10")


@cache
def intro_doc_id(language: str) -> str:
    """language dilindeki tanıtım belgesinin kimliği: ortam + dil + dosyanın SHA-256 özetinden türetilir."""
    with open(intro_file_path(language), "rb") as source:
        digest: str = hashlib.sha256(source.read()).hexdigest()
    environment: str = "development" if settings.IS_DEVELOPMENT else "production"
    return str(uuid.uuid5(_INTRO_NAMESPACE, f"{environment}:{language}:{digest}"))


def intro_doc_ids() -> set[str]:
    """
    Bugünkü dosyalara karşılık gelen tanıtım belgesi kimlikleri (her dilde bir tane). Özellik kapalıysa ya da dosya
    okunamıyorsa o kimlik yoktur: sohbet isteği dosyaya bağlı kalmaz.
    """
    if not settings.INTRO_DOCS_ENABLED:
        return set()
    ids: set[str] = set()
    for language in settings.INTRO_DOCS:
        try:
            ids.add(intro_doc_id(language))
        except OSError:
            logger.warning(f"Tanıtım belgesi dosyası okunamadı (dil={language})")
    return ids


def intro_file_path(language: str) -> str:
    """Tanıtım belgesinin depodaki PDF'inin yolu."""
    return os.path.join(settings.INTRO_DOCS_DIR, settings.INTRO_DOCS[language]["file"])


def ensure_intro_documents() -> None:
    """
    Sistem oturumunu açar; bugünkü dosyalara karşılık gelmeyen, başarısız ya da yarım kalmış tanıtım belgelerini
    (bilinen kimlikleriyle) siler, eksik olanları yükleme akışına verir. Hazır ve güncel belgeye dokunmaz.
    Bir dilin hatası diğerini engellemez; hata log'a yazılır, bir sonraki açılışta yeniden denenir.
    """
    create_session(settings.INTRO_SESSION_ID)
    expected: dict[str, str] = {intro_doc_id(language): language for language in settings.INTRO_DOCS}
    kept: set[str] = set()
    for document in list_documents(settings.INTRO_SESSION_ID):
        if document["doc_id"] in expected and document["status"] == settings.DOC_STATUS_READY:
            kept.add(document["doc_id"])
            continue
        try:
            remove_document(document)
        except Exception:
            logger.exception(f"Eski tanıtım belgesi silinemedi (doc_id={document['doc_id']})")
    for doc_id, language in expected.items():
        if doc_id in kept:
            continue
        try:
            _submit_intro_document(doc_id, language)
        except Exception:
            logger.exception(f"Tanıtım belgesi hazırlanamadı (dil={language})")


def _submit_intro_document(doc_id: str, language: str) -> None:
    """
    Tanıtım belgesini yükleme akışına verir. Ortak Qdrant'ta aynı kimlikle kalmış noktalar (ör. yerel veritabanı
    sıfırlandıysa) önce silinir; embedding, Qdrant kaydı ve özet arka plan sırasında yapılır.
    """
    delete_document_points(doc_id, None)
    with open(intro_file_path(language), "rb") as source:
        pdf_path: str = save_uploaded_pdf(doc_id, source)
    submit_source(doc_id, settings.INTRO_SESSION_ID, "pdf", settings.INTRO_DOCS[language]["title"], pdf_path)
    logger.info(f"Tanıtım belgesi hazırlanıyor (dil={language}, doc_id={doc_id})")


def start_intro_documents(wait_for: threading.Thread | None = None) -> threading.Thread | None:
    """
    ensure_intro_documents'ı açılışı bekletmeden ayrı iş parçacığında çalıştırır. wait_for: önce bitmesi gereken iş
    (yarım kalan belgelerin noktalarını silen iş parçacığı; aynı kimliğe yeni yazılan noktaları silmesin).
    Kapalıysa (INTRO_DOCS_ENABLED) None döndürür.
    """
    if not settings.INTRO_DOCS_ENABLED:
        return None

    def run() -> None:
        if wait_for is not None:
            wait_for.join()
        try:
            ensure_intro_documents()
        except Exception:
            logger.exception("Tanıtım belgeleri hazırlanamadı.")

    thread = threading.Thread(target=run, name="intro-documents", daemon=True)
    thread.start()
    return thread
