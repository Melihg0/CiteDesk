"""Yüklenmiş belgeler üzerindeki işlemler: listeleme, durum, PDF dosyası, silme ve yarım kalan işler."""
import os
from contextlib import suppress

from core.config import settings
from core.errors import ConflictError, NotFoundError
from core.messages import get_message
from db.documents import (
    delete_document_record,
    fail_stale_processing_documents,
    get_documents_by_ids,
    list_documents,
)
from services.sources.pdf import get_pdf_path
from services.vector.qdrant import delete_document_points


def list_all_documents(session_id: str) -> list[dict]:
    """Oturumun belgelerini durumlarıyla, en yeni üstte döndürür."""
    return list_documents(session_id)


def get_document(doc_id: str, session_id: str) -> dict:
    """Belgenin kaydını döndürür; yoksa ya da başka oturumunsa NotFoundError."""
    documents: list[dict] = get_documents_by_ids([doc_id], session_id)
    if not documents:
        raise NotFoundError("document_not_found")
    return documents[0]


def get_pdf_file(doc_id: str, session_id: str) -> tuple[str, str]:
    """
    Belgenin PDF'inin (diskteki yolu, adı) ikilisini döndürür. Belge yoksa, PDF değilse
    ya da dosya diskte yoksa (ör. başarısız belge) NotFoundError.
    """
    document: dict = get_document(doc_id, session_id)
    # Yol kayıttan değil adlandırma kuralından kurulur (Windows/Linux ayracı farkı olmasın)
    pdf_path: str = get_pdf_path(doc_id, document["title"])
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
    Belgenin verisini Qdrant noktaları, PDF dosyası, SQLite kaydı sırasıyla siler. Bir adım hata verirse
    sonrakiler çalışmaz; kayıt durduğu için silme yeniden denenebilir.
    """
    delete_document_points(document["doc_id"], document["qdrant_collection"])
    with suppress(FileNotFoundError):   # başarısız belgede dosya zaten silinmiştir
        os.remove(get_pdf_path(document["doc_id"], document["title"]))
    delete_document_record(document["doc_id"])


def fail_interrupted_documents() -> int:
    """
    Sunucu açılışında çağrılır: önceki kapanışta yarım kalan ('processing') belgeleri 'failed'
    yapar ve güncellenen belge sayısını döndürür.
    """
    return fail_stale_processing_documents(get_message("processing_interrupted"))
