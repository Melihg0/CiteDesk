"""
Kaynak türlerinin ortak yükleme akışı. Yeni bir tür SOURCE_TYPES tablosuna iki fonksiyon ekler;
chunk, embedding, Qdrant kaydı, ön özet ve durum güncellemesi bütün türlerde aynıdır.
"""
import logging
import os
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import BinaryIO, NamedTuple

from core.config import settings
from core.errors import (
    EmbeddingQuotaExhaustedError,
    InvalidInputError,
    ServiceBusyError,
    TooManyRequestsError,
    UpstreamError,
)
from core.messages import encode_message
from db.documents import count_documents_by_status, mark_document_failed, mark_document_ready, save_document_record
from services.chat.document_summary import generate_initial_summary
from services.embedding.service import generate_document_embeddings
from services.sources.chunking import chunk_extracted_pages
from services.sources.library import discard_failed_document
from services.sources.pdf import check_pdf, extract_pages_from_pdf, remove_pdf, save_uploaded_pdf
from services.vector.qdrant import save_document_to_qdrant

logger = logging.getLogger(__name__)


class SourceType(NamedTuple):
    """
    Bir kaynak türünün kendine özgü iki işi (location: dosya yolu ya da adres).
    check: istek içinde yapılan hızlı kontrol; (sayfa sayısı, parçalar) döndürür. Metin istekte
    çıkarılmıyorsa parçalar None olur ve extract arka planda çağrılır.
    extract: metni {"page_number": konum, "text": metin} parçalarına çıkarır; metin yoksa InvalidInputError.
    """

    check: Callable[[str], tuple[int | None, list[dict] | None]]
    extract: Callable[[str], list[dict]]


SOURCE_TYPES: dict[str, SourceType] = {
    "pdf": SourceType(check=check_pdf, extract=extract_pages_from_pdf),
}

# Arka plan işleri bu havuzda çalışır: aynı anda en fazla UPLOAD_MAX_PARALLEL_JOBS yükleme işlenir
processing_executor = ThreadPoolExecutor(
    max_workers=settings.UPLOAD_MAX_PARALLEL_JOBS,
    thread_name_prefix="doc-ingest"
)


def clean_title(filename: str | None) -> str:
    """
    İstemcinin gönderdiği dosya adından belge başlığı kurar: yol parçaları (/ ve \\) ile görünmeyen
    karakterler atılır, uzun ad uzantısı korunarak TITLE_MAX_CHARS'a kısaltılır.
    """
    name: str = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in " ".join(name.split()) if char.isprintable())
    if len(name) <= settings.TITLE_MAX_CHARS:
        return name
    stem, extension = os.path.splitext(name)
    return (stem[:max(0, settings.TITLE_MAX_CHARS - len(extension))] + extension)[:settings.TITLE_MAX_CHARS]


def upload_pdf(session_id: str, filename: str | None, uploaded_file: BinaryIO) -> dict:
    """
    Yüklenen PDF'i kaydeder ve ortak akışa verir. Uzantı ve sıra kontrolü dosya kaydedilmeden yapılır;
    kabul edilmeyen yüklemenin dosyası silinir. Yükleme cevabını döndürür.
    """
    title: str = clean_title(filename)
    if not title.lower().endswith(".pdf"):
        raise InvalidInputError("pdf_only")
    if count_documents_by_status(settings.DOC_STATUS_PROCESSING) >= settings.UPLOAD_MAX_PENDING_DOCUMENTS:
        raise TooManyRequestsError("upload_queue_full")

    doc_id: str = str(uuid.uuid4())
    pdf_path: str = save_uploaded_pdf(doc_id, uploaded_file)
    try:
        return submit_source(doc_id, session_id, "pdf", title, pdf_path)
    except BaseException:
        remove_pdf(doc_id)
        raise


def submit_source(doc_id: str, session_id: str, source_type: str, title: str, location: str) -> dict:
    """
    İstek içindeki hızlı işleri yapar (türün kontrolü, chunk'lama, 'processing' kaydı), kalanını
    arka plana verir ve yükleme cevabını döndürür.
    """
    page_count, pages = SOURCE_TYPES[source_type].check(location)
    chunks: list[dict] | None = None if pages is None else _chunk_pages(pages)
    chunk_count: int | None = None if chunks is None else len(chunks)

    save_document_record(
        doc_id=doc_id,
        session_id=session_id,
        title=title,
        source_type=source_type,
        source_path_or_url=location,
        page_count=page_count,
        chunk_count=chunk_count
    )
    processing_executor.submit(process_document_in_background, doc_id, source_type, title, location, chunks)

    return {
        "status": settings.DOC_STATUS_PROCESSING,
        "doc_id": doc_id,
        "title": title,
        "total_pages": page_count,
        "total_chunks": chunk_count
    }


def _chunk_pages(pages: list[dict]) -> list[dict]:
    """Parçaları chunk'lar; temizlikten sonra metin kalmıyorsa InvalidInputError."""
    chunks: list[dict] = chunk_extracted_pages(pages)
    if not chunks:
        raise InvalidInputError("pdf_no_text")
    return chunks


def process_document_in_background(
        doc_id: str, source_type: str, title: str, location: str, chunks: list[dict] | None
) -> None:
    """
    Yüklemenin yavaş kısmı: (gerekirse metin çıkarma ve chunk'lama), embedding, Qdrant kaydı, ön özet,
    'ready' durumu. Ön özet 'ready'den önce üretilir; belge hazır göründüğünde özeti de yazılmış olur.
    Özet hatası belgeyi bozmaz. Başka bir hatada belge 'failed' olur, hata log'a yazılır; yazılmış
    Qdrant noktaları ve dosyası silinir.
    """
    written_collection: str | None = None  # Qdrant'a yazma başladıysa noktaların bulunabileceği koleksiyon
    try:
        if chunks is None:
            chunks = _chunk_pages(SOURCE_TYPES[source_type].extract(location))
        vectors, used_model = generate_document_embeddings(chunks, title)
        written_collection = settings.EMBEDDING_MODELS[used_model]["collection"]
        target_collection: str = save_document_to_qdrant(doc_id, chunks, vectors, used_model)
        generate_initial_summary(doc_id, title, chunks)
        mark_document_ready(doc_id, used_model, target_collection, len(chunks))
    except Exception as error:
        logger.exception(f"Belge işlenemedi (doc_id={doc_id})")
        discard_failed_document(doc_id, written_collection)
        mark_document_failed(doc_id, encode_failure(error))


def encode_failure(error: Exception) -> str:
    """
    Arka planda oluşan hatayı belgeye yazılacak kullanıcı mesajının saklama biçimine çevirir; metin
    belge okunurken arayüz dilinde üretilir. Ham hata metni kullanıcıya gitmez.
    """
    if isinstance(error, EmbeddingQuotaExhaustedError):
        return encode_message("embedding_quota_daily")
    if isinstance(error, ServiceBusyError):
        return encode_message("service_busy")
    if isinstance(error, UpstreamError):
        return encode_message("processing_upstream_failed")
    if isinstance(error, InvalidInputError):
        return encode_message(error.message_key, **error.params)
    return encode_message("processing_unexpected")


def shutdown_processing() -> None:
    """Sırada bekleyen işleri iptal eder; çalışan işler bitene kadar süreç kapanmaz."""
    processing_executor.shutdown(wait=False, cancel_futures=True)
