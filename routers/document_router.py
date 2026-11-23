import os
import uuid
import httpx
from fastapi import APIRouter, UploadFile, File, HTTPException
from google.genai import errors as genai_errors
from core.config import settings
from services.media_services import save_uploaded_pdf, get_pdf_page_count, extract_pages_from_pdf
from services.text_service import chunk_extracted_pages
from services.embedding_service import CloudflareAPIError, generate_document_embeddings
from services.embedding_quota import EmbeddingQuotaExhaustedError
from services.qdrant_service import save_document_to_qdrant
from db.sqlite_db import save_document_record

router = APIRouter(prefix="/api/documents", tags=["Documents"])

MAX_PAGES_ERROR_DETAIL = "PDF en fazla {limit} sayfa olabilir (yüklenen: {count})."
EMBEDDING_QUOTA_DETAIL = "Günlük belge işleme hakkı doldu, lütfen yarın tekrar deneyin."
QUOTA_ERROR_DETAIL = "Servis şu an yoğun, lütfen sonra tekrar deneyin."
UPSTREAM_ERROR_DETAIL = "Belge işleme servisi yanıt vermedi, lütfen tekrar deneyin."


@router.post("/upload-pdf")
def upload_pdf_endpoint(uploaded_file: UploadFile = File(...)) -> dict:
    """
    PDF yükleme uç noktasi. Gelen dosyayi doğrular ve sirasiyla 
    kaydetme, okuma, parçalama, vektörleştirme ve veritabani servislerini çaliştirir.
    """
    if not uploaded_file.filename or not uploaded_file.filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=400,
            detail="Sadece PDF (.pdf) formatinda dosya yükleyebilirsiniz."
        )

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
        raise HTTPException(
            status_code=400,
            detail="PDF dosyasindan okunabilir metin çikarilamadi."
        )

    # 3. Sayfaları parçalara (chunk) böl (text_service)
    chunks: list[dict] = chunk_extracted_pages(pages_data)

    # 4. Modeli seç ve parçaları vektörleştir: Gemini veya Cloudflare (embedding_service)
    try:
        vectors, used_model = generate_document_embeddings(chunks, uploaded_file.filename)
    except EmbeddingQuotaExhaustedError:
        raise HTTPException(status_code=429, detail=EMBEDDING_QUOTA_DETAIL)
    except genai_errors.APIError as error:
        if error.code == 429:
            raise HTTPException(status_code=429, detail=QUOTA_ERROR_DETAIL)
        raise HTTPException(status_code=502, detail=UPSTREAM_ERROR_DETAIL)
    except CloudflareAPIError as error:
        if error.cf_code in (settings.CLOUDFLARE_DAILY_LIMIT_CODE, settings.CLOUDFLARE_CAPACITY_CODE):
            raise HTTPException(status_code=429, detail=QUOTA_ERROR_DETAIL)
        raise HTTPException(status_code=502, detail=UPSTREAM_ERROR_DETAIL)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail=UPSTREAM_ERROR_DETAIL)

    # 5. Vektörleri Qdrant'a kaydet (qdrant_service)
    target_collection: str = save_document_to_qdrant(doc_id, chunks, vectors, used_model)

    # 6. Belge kimliğini SQLite'a kaydet (sqlite_db)
    save_document_record(
        doc_id=doc_id,
        title=uploaded_file.filename,
        source_type="pdf",
        source_path_or_url=pdf_path,
        embedding_model=used_model,
        qdrant_collection=target_collection
    )

    return {
        "status": "success",
        "doc_id": doc_id,
        "title": uploaded_file.filename,
        "total_pages": len(pages_data),
        "total_chunks": len(chunks)
    }