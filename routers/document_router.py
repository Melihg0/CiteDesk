import logging
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
import httpx
from fastapi import APIRouter, UploadFile, File, HTTPException
from fastapi.responses import FileResponse
from google.genai import errors as genai_errors
from core.config import settings
from models.schemas import DocumentStatusResponse
from services.ingest.pdf import save_uploaded_pdf, get_pdf_page_count, extract_pages_from_pdf
from services.ingest.chunking import chunk_extracted_pages
from services.embedding.service import CloudflareAPIError, generate_document_embeddings
from services.embedding.quota import EmbeddingQuotaExhaustedError
from services.vector.qdrant import save_document_to_qdrant
from services.chat.document_summary import generate_initial_summary
from db.sqlite_db import (
    save_document_record,
    mark_document_ready,
    mark_document_failed,
    get_document_by_ids,
    count_documents_by_status,
    list_documents,
)

router = APIRouter(prefix="/api/documents", tags=["Documents"])
logger = logging.getLogger(__name__)

MAX_PAGES_ERROR_DETAIL = "PDF en fazla {limit} sayfa olabilir (yüklenen: {count})."
EMBEDDING_QUOTA_DETAIL = "Günlük belge işleme hakkı doldu, lütfen yarın tekrar deneyin."
QUOTA_ERROR_DETAIL = "Servis şu an yoğun, lütfen sonra tekrar deneyin."
UPSTREAM_ERROR_DETAIL = "Belge işleme servisi yanıt vermedi, lütfen tekrar deneyin."
UNEXPECTED_ERROR_DETAIL = "Belge işlenirken beklenmeyen bir hata oluştu, lütfen tekrar deneyin."
DOCUMENT_NOT_FOUND_DETAIL = "Belge bulunamadı."
PDF_NOT_FOUND_DETAIL = "PDF dosyası bulunamadı."
UPLOAD_QUEUE_FULL_DETAIL = "Şu an çok fazla belge işleniyor, lütfen birkaç dakika sonra tekrar deneyin."

# Arka plan işleri bu havuzda çalışır: aynı anda en fazla UPLOAD_MAX_PARALLEL_JOBS yükleme işlenir
processing_executor = ThreadPoolExecutor(
    max_workers=settings.UPLOAD_MAX_PARALLEL_JOBS,
    thread_name_prefix="doc-ingest"
)


def get_failure_message(error: Exception) -> str:
    """
    Arka planda oluşan hatayi kullaniciya gösterilecek sabit Türkçe mesaja çevirir.
    Tanimadigi hatalar için UNEXPECTED_ERROR_DETAIL döner; ham hata metni kullaniciya gitmez.
    """
    if isinstance(error, EmbeddingQuotaExhaustedError):
        return EMBEDDING_QUOTA_DETAIL
    if isinstance(error, genai_errors.APIError):
        return QUOTA_ERROR_DETAIL if error.code == 429 else UPSTREAM_ERROR_DETAIL
    if isinstance(error, CloudflareAPIError):
        if error.cf_code in (settings.CLOUDFLARE_DAILY_LIMIT_CODE, settings.CLOUDFLARE_CAPACITY_CODE):
            return QUOTA_ERROR_DETAIL
        return UPSTREAM_ERROR_DETAIL
    if isinstance(error, httpx.HTTPError):
        return UPSTREAM_ERROR_DETAIL
    return UNEXPECTED_ERROR_DETAIL


def process_document_in_background(doc_id: str, pdf_path: str, title: str, chunks: list[dict]) -> None:
    """
    Yüklenen belgenin yavas kismini arka planda yapar: embedding, Qdrant kaydi, ön özet, 'ready' durumu.
    Ön özet 'ready'den önce üretilir; böylece belge hazir göründügünde özeti de yazilmis olur.
    Özet hatasi belgeyi bozmaz. Baska herhangi bir hata olursa belgeyi 'failed' yapar, hatayi log'a yazar ve PDF'i siler.
    """
    try:
        vectors, used_model = generate_document_embeddings(chunks, title)
        target_collection: str = save_document_to_qdrant(doc_id, chunks, vectors, used_model)
        generate_initial_summary(doc_id, title, chunks)
        mark_document_ready(doc_id, used_model, target_collection)
    except Exception as error:
        logger.exception(f"Belge işlenemedi (doc_id={doc_id})")
        mark_document_failed(doc_id, get_failure_message(error))
        if os.path.exists(pdf_path):
            os.remove(pdf_path)


@router.post("/upload-pdf", status_code=202)
def upload_pdf_endpoint(uploaded_file: UploadFile = File(...)) -> dict:
    """
    PDF yükleme uç noktasi. Hizli isleri istek içinde yapar (kaydetme, sayfa kontrolü, okuma,
    parçalama, kayit açma); embedding ve Qdrant kaydini arka plana birakir ve hemen döner.
    """
    if not uploaded_file.filename or not uploaded_file.filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=400,
            detail="Sadece PDF (.pdf) formatinda dosya yükleyebilirsiniz."
        )

    # 0. İşlenen belge sayısı sınırdaysa dosyayı kaydetmeden reddet (sqlite_db)
    if count_documents_by_status(settings.DOC_STATUS_PROCESSING) >= settings.UPLOAD_MAX_PENDING_DOCUMENTS:
        raise HTTPException(status_code=429, detail=UPLOAD_QUEUE_FULL_DETAIL)

    doc_id: str = str(uuid.uuid4())

    # 1. Dosyayı diske kaydet (media_service)
    pdf_path: str = save_uploaded_pdf(doc_id, uploaded_file)

    # 1b. Sayfa sınırını kontrol et; aşarsa dosyayı sil ve reddet (media_service)
    page_count: int = get_pdf_page_count(pdf_path)
    if page_count > settings.MAX_PDF_PAGES:
        os.remove(pdf_path)
        raise HTTPException(
            status_code=400,
            detail=MAX_PAGES_ERROR_DETAIL.format(limit=settings.MAX_PDF_PAGES, count=page_count)
        )

    # 2. PDF'ten sayfaları oku (media_service)
    pages_data: list[dict] = extract_pages_from_pdf(pdf_path)
    if not pages_data:
        os.remove(pdf_path)
        raise HTTPException(
            status_code=400,
            detail="PDF dosyasindan okunabilir metin çikarilamadi."
        )

    # 3. Sayfaları parçalara (chunk) böl (ingest/chunking)
    chunks: list[dict] = chunk_extracted_pages(pages_data)

    # 4. Belge kaydini 'processing' durumunda aç (sqlite_db)
    save_document_record(
        doc_id=doc_id,
        title=uploaded_file.filename,
        source_type="pdf",
        source_path_or_url=pdf_path,
        page_count=page_count,
        chunk_count=len(chunks)
    )

    # 5. Embedding + Qdrant + 'ready' işini arka plana ver (UploadFile değil, yalnızca düz veri gider)
    processing_executor.submit(
        process_document_in_background, doc_id, pdf_path, uploaded_file.filename, chunks
    )

    return {
        "status": settings.DOC_STATUS_PROCESSING,
        "doc_id": doc_id,
        "title": uploaded_file.filename,
        "total_pages": page_count,
        "total_chunks": len(chunks)
    }


@router.get("", response_model=list[DocumentStatusResponse])
def list_documents_endpoint() -> list[dict]:
    """Tüm belgeleri durumlarıyla, en yeni üstte döndürür. Arayüzün belge listesi bunu kullanır."""
    return list_documents()


@router.get("/{doc_id}/pdf", response_class=FileResponse)
def get_document_pdf_endpoint(doc_id: str) -> FileResponse:
    """
    Belgenin PDF dosyasını tarayıcıda açılacak biçimde (inline) döndürür.
    Belge yoksa, PDF değilse ya da dosya diskte yoksa (ör. başarısız belge) 404 verir.
    """
    documents: list[dict] = get_document_by_ids([doc_id])
    if not documents:
        raise HTTPException(status_code=404, detail=DOCUMENT_NOT_FOUND_DETAIL)

    # Yol kayıttan değil, save_uploaded_pdf'in adlandırma kuralından kurulur (Windows/Linux ayracı farkı olmasın)
    pdf_path: str = os.path.join(settings.UPLOAD_DIR, f"{doc_id}_{documents[0]['title']}")
    if documents[0]["source_type"] != "pdf" or not os.path.isfile(pdf_path):
        raise HTTPException(status_code=404, detail=PDF_NOT_FOUND_DETAIL)

    return FileResponse(
        pdf_path,
        media_type="application/pdf",
        filename=documents[0]["title"],
        content_disposition_type="inline",
    )


@router.get("/{doc_id}", response_model=DocumentStatusResponse)
def get_document_status_endpoint(doc_id: str) -> dict:
    """
    Belgenin durumunu döndürür (processing / ready / failed, hata mesaji, sayfa ve chunk sayisi).
    Arayüz yüklemeden sonra bu uç noktayi belli araliklarla sorar.
    """
    documents: list[dict] = get_document_by_ids([doc_id])
    if not documents:
        raise HTTPException(status_code=404, detail=DOCUMENT_NOT_FOUND_DETAIL)
    return documents[0]
