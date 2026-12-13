"""
Kaynak türlerinin ortak yükleme akışı. Yeni bir tür SOURCE_TYPES tablosuna iki fonksiyon ekler;
chunk, embedding, Qdrant kaydı, ön özet ve durum güncellemesi bütün türlerde aynıdır.
"""
import logging
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import BinaryIO
from urllib.parse import urlsplit

from core.config import settings
from core.errors import (
    EmbeddingQuotaExhaustedError,
    InvalidInputError,
    ServiceBusyError,
    TooManyRequestsError,
    UpstreamError,
    WebFetchError,
    YouTubeTextUnavailableError,
)
from core.messages import encode_message
from db.documents import (
    count_documents_by_status,
    count_pending_ocr_documents,
    count_session_documents_by_status,
    find_document_by_location,
    find_pdf_by_name_and_pages,
    mark_document_failed,
    mark_document_ready,
    save_document_record,
    save_ocr_record,
    set_ocr_pages,
    update_document_title,
)
from services.chat.document_summary import generate_initial_summary
from services.embedding.service import generate_document_embeddings
from services.session.limits import UploadTicket, charge_parts, refund_failed_upload, release_upload, use_upload_ticket
from services.sources.library import discard_failed_document
from services.sources.chunking import chunk_timed_lines
from services.sources.pdf import check_pdf, extract_scanned_pdf, remove_pdf, save_uploaded_pdf, stop_pdf_processes
from services.sources.source_types import ExtractedSource, SourceType
from services.sources.web import check_web, chunk_web_parts, extract_web
from services.sources.youtube import check_youtube, extract_youtube
from services.sources.youtube_download import build_watch_url
from services.vector.keyword import index_document_chunks
from services.vector.qdrant import save_document_to_qdrant

logger = logging.getLogger(__name__)


def _extract_scanned(location: str, page_count: int) -> ExtractedSource:
    pages, ocr_pages = extract_scanned_pdf(location, page_count)
    return ExtractedSource(pages, ocr_pages=ocr_pages)


SOURCE_TYPES: dict[str, SourceType] = {
    "pdf": SourceType(check=check_pdf, extract_scanned=_extract_scanned),
    "youtube": SourceType(
        check=check_youtube, extract=extract_youtube, chunk=chunk_timed_lines, empty_text_key="youtube_no_speech"
    ),
    "web": SourceType(check=check_web, extract=extract_web, chunk=chunk_web_parts, empty_text_key="web_no_text"),
}

# Arka plan işleri bu havuzda çalışır: aynı anda en fazla UPLOAD_MAX_PARALLEL_JOBS yükleme işlenir
processing_executor = ThreadPoolExecutor(
    max_workers=settings.UPLOAD_MAX_PARALLEL_JOBS,
    thread_name_prefix="doc-ingest"
)
# Taranmış PDF'ler burada tek tek okunur (dakikalar sürebilir), sonra yukarıdaki sıraya geçer: metinli yüklemeler beklemez
ocr_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="doc-ocr")
# Sıra kontrolü ile 'processing' kaydının açılışı arasına başka yükleme girmesin (tek worker: süreç içi kilit yeter)
_queue_lock = threading.Lock()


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


def upload_pdf(session_id: str, filename: str | None, uploaded_file: BinaryIO, ticket: UploadTicket | None = None) -> dict:
    """
    Yüklenen PDF'i kaydeder ve ortak akışa verir. Uzantı ve sıra kontrolü dosya kaydedilmeden yapılır;
    kabul edilmeyen yüklemenin dosyası silinir. ticket: arka planda işlenemezse geri verilecek yükleme hakkı.
    Yükleme cevabını döndürür.
    """
    title: str = clean_title(filename)
    if not title.lower().endswith(".pdf"):
        raise InvalidInputError("pdf_only")
    _ensure_queue_has_room(session_id, check_session=False)   # oturum payı, aynı PDF kontrolünden sonra (submit_source)

    doc_id: str = str(uuid.uuid4())
    pdf_path: str = save_uploaded_pdf(doc_id, uploaded_file)
    try:
        response: dict = submit_source(doc_id, session_id, "pdf", title, pdf_path, ticket)
    except BaseException:
        remove_pdf(doc_id)
        raise
    if response["already_added"]:   # oturumda aynı PDF var: yeni dosya ve harcanan haklar bırakılır, ret sayılmaz
        remove_pdf(doc_id)
        release_upload(ticket)
    return response


def upload_youtube(session_id: str, video_id: str, ticket: UploadTicket | None = None) -> dict:
    """
    YouTube videosunu ortak akışa verir. Başlık, metin arka planda getirilirken gerçek başlıkla değişir;
    o zamana kadar video kimliğidir. Sıra ya da oturumun işlem payı doluysa TooManyRequestsError. Yükleme cevabını döndürür.
    """
    _ensure_queue_has_room(session_id)
    return submit_source(str(uuid.uuid4()), session_id, "youtube", video_id, build_watch_url(video_id), ticket)


def upload_web(session_id: str, url: str, ticket: UploadTicket | None = None) -> dict:
    """
    Web sayfasını ortak akışa verir (url parse_web_upload_url'den geçmiş olmalı). Başlık, sayfa arka planda
    getirilirken sayfanın başlığıyla değişir; o zamana kadar alan adıdır. Sıra ya da oturumun işlem payı doluysa TooManyRequestsError.
    """
    _ensure_queue_has_room(session_id)
    return submit_source(str(uuid.uuid4()), session_id, "web", _tidy_text_title(urlsplit(url).hostname), url, ticket)


def _ensure_queue_has_room(session_id: str, check_session: bool = True) -> None:
    """
    Bekleyen belge sayısı sınıra ulaştıysa ya da (check_session açıkken) oturumun işlenen belgesi kendi sınırına
    ulaştıysa TooManyRequestsError (dosya kaydedilmeden ya da iş verilmeden).
    """
    if count_documents_by_status(settings.DOC_STATUS_PROCESSING) >= settings.UPLOAD_MAX_PENDING_DOCUMENTS:
        raise TooManyRequestsError("upload_queue_full")
    if check_session and count_session_documents_by_status(session_id, settings.DOC_STATUS_PROCESSING) >= settings.UPLOAD_MAX_PENDING_PER_SESSION:
        raise TooManyRequestsError("upload_session_busy", limit=settings.UPLOAD_MAX_PENDING_PER_SESSION)


def find_existing_youtube_upload(session_id: str, video_id: str) -> dict | None:
    """Oturumda aynı video varsa onun yükleme cevabını (already_added=True), yoksa None döndürür."""
    return find_existing_upload(session_id, "youtube", build_watch_url(video_id))


def find_existing_upload(session_id: str, source_type: str, location: str) -> dict | None:
    """
    Oturumda aynı kaynak (tür + adres) zaten işleniyor ya da hazırsa onun yükleme cevabını (already_added=True)
    döndürür; yoksa ya da önceki deneme başarısız olduysa None.
    """
    document: dict | None = find_document_by_location(session_id, source_type, location)
    if document is None:
        return None
    return {
        "status": document["status"],
        "doc_id": document["doc_id"],
        "title": document["title"],
        "total_pages": document["page_count"],
        "total_chunks": document["chunk_count"],
        "already_added": True,
    }


def submit_source(
        doc_id: str, session_id: str, source_type: str, title: str, location: str, ticket: UploadTicket | None = None
) -> dict:
    """
    İstek içindeki hızlı işleri yapar (türün kontrolü, chunk'lama, 'processing' kaydı), kalanını
    arka plana verir ve yükleme cevabını döndürür. Sıra (taranmış belgede OCR sırası) ya da oturumun işlem payı doluysa
    TooManyRequestsError. Sayfa sayısı istekte bilinen kaynakta (PDF) sayfa kadar belge parçası ticket'ın bütçesinden
    düşülür (taranmış PDF'te OCR başlamadan); oturumda aynı adlı ve aynı sayfa sayılı PDF zaten varsa kayıt açılmaz,
    hiçbir hak düşülmez ve o belgenin cevabı (already_added=True) döner. Arka plan işi başarısız olursa ticket'taki
    haklar geri verilir.
    """
    source: SourceType = SOURCE_TYPES[source_type]
    page_count, pages = source.check(location)
    chunks: list[dict] | None = None if pages is None else _chunk_pages(source_type, pages)
    chunk_count: int | None = None if chunks is None else len(chunks)
    scanned: bool = pages is None and source.extract_scanned is not None

    with _queue_lock:
        if source_type == "pdf" and (existing := find_pdf_by_name_and_pages(session_id, title, page_count)):
            return {
                "status": existing["status"],
                "doc_id": existing["doc_id"],
                "title": existing["title"],
                "total_pages": existing["page_count"],
                "total_chunks": existing["chunk_count"],
                "already_added": True,
            }
        _ensure_queue_has_room(session_id)   # istekteki ilk kontrolden sonra başka yüklemeler sırayı doldurmuş olabilir
        if scanned and count_pending_ocr_documents() >= settings.OCR_MAX_PENDING_DOCUMENTS:
            raise TooManyRequestsError("ocr_queue_full")
        if page_count:
            charge_parts(ticket, page_count)
        save_document_record(
            doc_id=doc_id,
            session_id=session_id,
            title=title,
            source_type=source_type,
            source_path_or_url=location,
            page_count=page_count,
            chunk_count=chunk_count
        )
        if scanned:
            save_ocr_record(doc_id)
    if scanned:
        ocr_executor.submit(read_scanned_in_background, doc_id, source_type, title, location, page_count, ticket)
    else:
        processing_executor.submit(process_document_in_background, doc_id, source_type, title, location, chunks, ticket)

    return {
        "status": settings.DOC_STATUS_PROCESSING,
        "doc_id": doc_id,
        "title": title,
        "total_pages": page_count,
        "total_chunks": chunk_count,
        "already_added": False
    }


def _chunk_pages(source_type: str, pages: list[dict]) -> list[dict]:
    """
    Parçaları türün kendi yöntemiyle chunk'lar. Temizlikten sonra metin kalmıyorsa ya da chunk sayısı
    MAX_DOCUMENT_CHUNKS'ı aşıyorsa (tek belge günlük embedding hakkının büyük kısmını harcamasın) InvalidInputError.
    """
    source: SourceType = SOURCE_TYPES[source_type]
    chunks: list[dict] = source.chunk(pages)
    if not chunks:
        raise InvalidInputError(source.empty_text_key)
    if len(chunks) > settings.MAX_DOCUMENT_CHUNKS:
        raise InvalidInputError("document_too_many_chunks", limit=settings.MAX_DOCUMENT_CHUNKS, count=len(chunks))
    return chunks


def _tidy_text_title(title: str | None) -> str:
    """Kaynağın kendi başlığını (dosya adı değil; '/' içerebilir) boşlukları sadeleştirip kısaltır."""
    text: str = "".join(char for char in " ".join((title or "").split()) if char.isprintable())
    return text[:settings.TITLE_MAX_CHARS]


def _adopt_extracted_title(doc_id: str, current_title: str, extracted_title: str | None) -> str:
    """Kaynağın bulduğu gerçek başlığı (varsa) temizleyip kayda yazar; kullanılacak başlığı döndürür."""
    cleaned: str = _tidy_text_title(extracted_title)
    if not cleaned or cleaned == current_title:
        return current_title
    update_document_title(doc_id, cleaned)
    return cleaned


def read_scanned_in_background(
        doc_id: str, source_type: str, title: str, location: str, page_count: int, ticket: UploadTicket | None = None
) -> None:
    """
    OCR sırasının işi: metni çıkarır, OCR ile okunan sayfaları kaydeder, chunk'lar ve belgeyi ortak sıraya verir.
    Hata olursa belge 'failed' olur ve yükleme hakkı geri verilir.
    """
    try:
        extracted: ExtractedSource = SOURCE_TYPES[source_type].extract_scanned(location, page_count)
        set_ocr_pages(doc_id, extracted.ocr_pages or [])
        chunks: list[dict] = _chunk_pages(source_type, extracted.parts)
        processing_executor.submit(process_document_in_background, doc_id, source_type, title, location, chunks, ticket)
    except Exception as error:
        _fail_document(doc_id, error, None, ticket)


def process_document_in_background(
        doc_id: str, source_type: str, title: str, location: str, chunks: list[dict] | None, ticket: UploadTicket | None = None
) -> None:
    """
    Yüklemenin yavaş kısmı: (gerekirse metin çıkarma ve chunk'lama), embedding, Qdrant kaydı, kelime araması
    tablosu, ön özet, 'ready' durumu. Ön özet 'ready'den önce üretilir; belge hazır göründüğünde özeti de yazılmış olur.
    Uzunluğu ancak getirilince bilinen kaynak (web sayfası) chunk sayısı kadar belge parçası harcar; YouTube kendi süresiyle
    extract içinde harcar. Bütçe yetmezse belge işlenmeden 'failed' olur. Özet hatası belgeyi bozmaz. Başka bir hatada
    belge 'failed' olur, hata log'a yazılır; yazılmış Qdrant noktaları, kelime araması satırları ve dosyası silinir,
    yükleme hakları geri verilir.
    """
    written_collection: str | None = None  # Qdrant'a yazma başladıysa noktaların bulunabileceği koleksiyon
    try:
        if chunks is None:
            with use_upload_ticket(ticket):
                extracted: ExtractedSource = SOURCE_TYPES[source_type].extract(location)
            title = _adopt_extracted_title(doc_id, title, extracted.title)
            chunks = _chunk_pages(source_type, extracted.parts)
            if ticket is not None and not ticket.part_entries:
                charge_parts(ticket, len(chunks))
        vectors, used_model = generate_document_embeddings(chunks, title)
        written_collection = settings.EMBEDDING_MODELS[used_model]["collection"]
        target_collection: str = save_document_to_qdrant(doc_id, chunks, vectors, used_model)
        index_document_chunks(doc_id, chunks)
        generate_initial_summary(doc_id, title, chunks)
        mark_document_ready(doc_id, used_model, target_collection, len(chunks))
    except Exception as error:
        _fail_document(doc_id, error, written_collection, ticket)


def _fail_document(doc_id: str, error: Exception, written_collection: str | None, ticket: UploadTicket | None) -> None:
    """
    Arka planda işlenemeyen belgenin verisini siler, kaydını hata mesajıyla 'failed' yapar; yükleme hakkını geri verir
    (reddedilen yükleme sayacına yazılır). Hak, silme ya da kayıt hata verse de geri verilir.
    """
    logger.error(f"Belge işlenemedi (doc_id={doc_id})", exc_info=error)
    try:
        discard_failed_document(doc_id, written_collection)
        mark_document_failed(doc_id, encode_failure(error))
    finally:
        refund_failed_upload(ticket)


def encode_failure(error: Exception) -> str:
    """
    Arka planda oluşan hatayı belgeye yazılacak kullanıcı mesajının saklama biçimine çevirir; metin
    belge okunurken arayüz dilinde üretilir. Ham hata metni kullanıcıya gitmez.
    """
    if isinstance(error, EmbeddingQuotaExhaustedError):
        return encode_message("embedding_quota_daily")
    if isinstance(error, ServiceBusyError):
        return encode_message("service_busy")
    if isinstance(error, (YouTubeTextUnavailableError, WebFetchError, TooManyRequestsError)):
        return encode_message(error.message_key, **error.params)
    if isinstance(error, UpstreamError):
        return encode_message("processing_upstream_failed")
    if isinstance(error, InvalidInputError):
        return encode_message(error.message_key, **error.params)
    return encode_message("processing_unexpected")


def shutdown_processing() -> None:
    """Sırada bekleyen işleri iptal eder; çalışan işler bitene kadar süreç kapanmaz."""
    ocr_executor.shutdown(wait=False, cancel_futures=True)
    stop_pdf_processes()
    processing_executor.shutdown(wait=False, cancel_futures=True)
