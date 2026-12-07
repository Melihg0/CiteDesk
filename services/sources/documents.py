"""Yüklenmiş belgeler üzerindeki işlemler: listeleme, durum, PDF dosyası ve yarım kalan işler."""
import os

from core.errors import NotFoundError
from core.messages import get_message
from db.documents import fail_stale_processing_documents, get_documents_by_ids, list_documents
from services.sources.pdf import get_pdf_path


def list_all_documents() -> list[dict]:
    """Tüm belgeleri durumlarıyla, en yeni üstte döndürür."""
    return list_documents()


def get_document(doc_id: str) -> dict:
    """Belgenin kaydını döndürür; yoksa NotFoundError."""
    documents: list[dict] = get_documents_by_ids([doc_id])
    if not documents:
        raise NotFoundError("document_not_found")
    return documents[0]


def get_pdf_file(doc_id: str) -> tuple[str, str]:
    """
    Belgenin PDF'inin (diskteki yolu, adı) ikilisini döndürür. Belge yoksa, PDF değilse
    ya da dosya diskte yoksa (ör. başarısız belge) NotFoundError.
    """
    document: dict = get_document(doc_id)
    # Yol kayıttan değil adlandırma kuralından kurulur (Windows/Linux ayracı farkı olmasın)
    pdf_path: str = get_pdf_path(doc_id, document["title"])
    if document["source_type"] != "pdf" or not os.path.isfile(pdf_path):
        raise NotFoundError("pdf_not_found")
    return pdf_path, document["title"]


def fail_interrupted_documents() -> int:
    """
    Sunucu açılışında çağrılır: önceki kapanışta yarım kalan ('processing') belgeleri 'failed'
    yapar ve güncellenen belge sayısını döndürür.
    """
    return fail_stale_processing_documents(get_message("processing_interrupted"))
