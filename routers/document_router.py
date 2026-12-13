from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse

from models.schemas import DocumentStatusResponse, WebUploadRequest, YouTubeUploadRequest
from routers.session_router import get_client_ip, get_session_id, get_ui_language
from services.session.limits import reserve_upload
from services.sources.library import delete_document, get_document_status, get_pdf_file, list_all_documents
from services.sources.pipeline import (
    find_existing_upload,
    find_existing_youtube_upload,
    upload_pdf,
    upload_web,
    upload_youtube,
)
from services.sources.web import parse_web_upload_url
from services.sources.youtube import ensure_youtube_available, parse_youtube_url

router = APIRouter(prefix="/api/documents", tags=["Documents"])


@router.post("/upload-pdf", status_code=202)
def upload_pdf_endpoint(
    uploaded_file: UploadFile = File(...),
    session_id: str = Depends(get_session_id),
    client_ip: str = Depends(get_client_ip),
) -> dict:
    """PDF yükler. Hızlı kontroller istekte yapılır; embedding ve Qdrant kaydı arka planda sürer."""
    with reserve_upload(session_id, client_ip) as ticket:
        return upload_pdf(session_id, uploaded_file.filename, uploaded_file.file, ticket)


@router.post("/upload-youtube", status_code=202)
def upload_youtube_endpoint(
    request: YouTubeUploadRequest,
    session_id: str = Depends(get_session_id),
    client_ip: str = Depends(get_client_ip),
) -> dict:
    """
    YouTube videosu ekler. Adres istekte kontrol edilir; metin (altyazı ya da Whisper) arka planda getirilir.
    Aynı video oturumda zaten varsa yeni kayıt açılmaz ve yükleme hakkı harcanmaz.
    """
    video_id: str = parse_youtube_url(request.url)
    existing: dict | None = find_existing_youtube_upload(session_id, video_id)
    if existing is not None:
        return existing
    ensure_youtube_available()
    with reserve_upload(session_id, client_ip) as ticket:
        return upload_youtube(session_id, video_id, ticket)


@router.post("/upload-web", status_code=202)
def upload_web_endpoint(
    request: WebUploadRequest,
    session_id: str = Depends(get_session_id),
    client_ip: str = Depends(get_client_ip),
) -> dict:
    """
    Web sayfası ekler. Adres istekte kontrol edilir; sayfa arka planda getirilir ve metni çıkarılır.
    Aynı adres oturumda zaten varsa yeni kayıt açılmaz ve yükleme hakkı harcanmaz.
    """
    url: str = parse_web_upload_url(request.url)
    existing: dict | None = find_existing_upload(session_id, "web", url)
    if existing is not None:
        return existing
    with reserve_upload(session_id, client_ip) as ticket:
        return upload_web(session_id, url, ticket)


@router.get("", response_model=list[DocumentStatusResponse])
def list_documents_endpoint(
    session_id: str = Depends(get_session_id), language: str = Depends(get_ui_language)
) -> list[dict]:
    """Oturumun belgelerini durumlarıyla, en yeni üstte döndürür. Arayüzün belge listesi bunu kullanır."""
    return list_all_documents(session_id, language)


@router.get("/{doc_id}/pdf", response_class=FileResponse)
def get_document_pdf_endpoint(doc_id: str, session_id: str = Depends(get_session_id)) -> FileResponse:
    """Belgenin PDF dosyasını tarayıcıda açılacak biçimde (inline) döndürür; yoksa 404."""
    pdf_path, filename = get_pdf_file(doc_id, session_id)
    return FileResponse(pdf_path, media_type="application/pdf", filename=filename, content_disposition_type="inline")


@router.get("/{doc_id}", response_model=DocumentStatusResponse)
def get_document_status_endpoint(
    doc_id: str, session_id: str = Depends(get_session_id), language: str = Depends(get_ui_language)
) -> dict:
    """
    Belgenin durumunu döndürür (processing / ready / failed, hata mesajı, sayfa ve chunk sayısı).
    Arayüz yüklemeden sonra bu uç noktayı belli aralıklarla sorar.
    """
    return get_document_status(doc_id, session_id, language)


@router.delete("/{doc_id}", status_code=204)
def delete_document_endpoint(doc_id: str, session_id: str = Depends(get_session_id)) -> None:
    """Belgeyi siler. İşlenmekte olan belge 409, olmayan ya da başkasının belgesi 404."""
    delete_document(doc_id, session_id)
