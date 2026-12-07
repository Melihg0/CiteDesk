from fastapi import APIRouter, File, UploadFile
from fastapi.responses import FileResponse

from models.schemas import DocumentStatusResponse
from services.sources.documents import get_document, get_pdf_file, list_all_documents
from services.sources.pipeline import upload_pdf

router = APIRouter(prefix="/api/documents", tags=["Documents"])


@router.post("/upload-pdf", status_code=202)
def upload_pdf_endpoint(uploaded_file: UploadFile = File(...)) -> dict:
    """PDF yükler. Hızlı kontroller istekte yapılır; embedding ve Qdrant kaydı arka planda sürer."""
    return upload_pdf(uploaded_file.filename, uploaded_file.file)


@router.get("", response_model=list[DocumentStatusResponse])
def list_documents_endpoint() -> list[dict]:
    """Tüm belgeleri durumlarıyla, en yeni üstte döndürür. Arayüzün belge listesi bunu kullanır."""
    return list_all_documents()


@router.get("/{doc_id}/pdf", response_class=FileResponse)
def get_document_pdf_endpoint(doc_id: str) -> FileResponse:
    """Belgenin PDF dosyasını tarayıcıda açılacak biçimde (inline) döndürür; yoksa 404."""
    pdf_path, filename = get_pdf_file(doc_id)
    return FileResponse(pdf_path, media_type="application/pdf", filename=filename, content_disposition_type="inline")


@router.get("/{doc_id}", response_model=DocumentStatusResponse)
def get_document_status_endpoint(doc_id: str) -> dict:
    """
    Belgenin durumunu döndürür (processing / ready / failed, hata mesajı, sayfa ve chunk sayısı).
    Arayüz yüklemeden sonra bu uç noktayı belli aralıklarla sorar.
    """
    return get_document(doc_id)
