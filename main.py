import json
import logging
import mimetypes
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from core.config import settings
from core.errors import (
    AppError,
    ConflictError,
    ExternalServiceError,
    FileTooLargeError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
    ServiceBusyError,
    TooManyRequestsError,
    UpstreamError,
    YouTubeBlockedError,
)
from core.messages import get_message
from db.connection import init_sqlite
from db.qdrant_db import init_qdrant
from routers.body_limit import UPLOAD_PATH, BodyTooLargeError, RequestBodyLimit
from routers.chat_router import router as chat_router
from routers.document_router import router as document_router
from routers.legal_router import router as legal_router
from routers.session_router import attach_session, ensure_same_site_write, get_client_ip, get_ui_language
from routers.session_router import router as session_router
from services.chat.conversation_summary import shutdown_summaries
from services.legal.analysis import fail_interrupted_analyses, shutdown_analyses
from services.session.lifecycle import start_cleanup, stop_cleanup
from services.session.limits import ensure_upload_room
from services.sources.intro import start_intro_documents
from services.sources.library import delete_orphan_pdfs, fail_interrupted_documents, start_discarding_points
from services.sources.pipeline import shutdown_processing
from services.sources.youtube_download import clear_audio_dir

# Uygulama hatalarının HTTP durum kodları; alt sınıf listede yoksa en yakın üst sınıfın kodu geçerlidir
STATUS_BY_ERROR: dict[type[AppError], int] = {
    InvalidInputError: 400,
    ForbiddenError: 403,
    NotFoundError: 404,
    ConflictError: 409,
    FileTooLargeError: 413,
    TooManyRequestsError: 429,
    ServiceBusyError: 429,
    YouTubeBlockedError: 429,   # canlıda 502 gövdesi arayüze ulaşmadı; 429 ile bilinen mesaj gösterilir
    UpstreamError: 502,
    AppError: 500,
}

logging.basicConfig(level=logging.INFO)  # uygulama loglarını (embedding/limiter vb.) terminalde göster
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    init_sqlite()
    stale_ids: list[str] = fail_interrupted_documents()
    if stale_ids:
        logger.warning(f"{len(stale_ids)} belge 'işleniyor' durumunda kalmıştı, 'hata' yapıldı.")
    if stale_analyses := fail_interrupted_analyses():
        logger.warning(f"{stale_analyses} hukuk analizi 'işleniyor' durumunda kalmıştı, 'hata' yapıldı.")
    init_qdrant()
    if cleared := clear_audio_dir():
        logger.warning(f"Önceki çalışmadan kalan {cleared} geçici ses klasörü silindi.")
    discarding = start_discarding_points(stale_ids)
    # Yarım kalan belgeler 'hata' yapıldıktan sonra başlar; geliştirmede kapalıdır
    if settings.CLEANUP_ENABLED:
        orphan_count: int = delete_orphan_pdfs()
        if orphan_count:
            logger.warning(f"Kaydı olmayan {orphan_count} PDF silindi.")
        start_cleanup()
    # Sahipsiz dosya taramasından sonra: kaydı henüz yazılmamış tanıtım PDF'i silinmesin
    start_intro_documents(wait_for=discarding)
    yield
    stop_cleanup()
    shutdown_processing()
    shutdown_summaries()
    shutdown_analyses()
    logger.info("Sırada bekleyen belge, sohbet özeti ve hukuk analizi işleri iptal edildi.")


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    lifespan=lifespan,
    docs_url="/docs" if settings.API_DOCS_ENABLED else None,
    redoc_url="/redoc" if settings.API_DOCS_ENABLED else None,
    openapi_url="/openapi.json" if settings.API_DOCS_ENABLED else None,
)
class SecurityHeaders:
    """Her cevaba config.SECURITY_HEADERS başlıklarını ekler (cevap kendisi koyduysa dokunmaz); Swagger sayfaları CSP almaz."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        csp_exempt: bool = scope["path"].startswith(settings.CSP_EXEMPT_PATH_PREFIXES)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in settings.SECURITY_HEADERS.items():
                    if not (csp_exempt and name == "Content-Security-Policy"):
                        headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_with_headers)


async def guard_api_writes(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """
    Gövde okunmadan önceki kontroller (attach_session'ın içinde çalışır): başka bir siteden gönderilen ve veri değiştiren
    tarayıcı isteği 403 (ziyaretçinin IP hakkını başka site harcatamasın); yükleme ya da reddedilen yükleme hakkı bitmişse
    PDF yüklemesi 20 MB'lık gövde okunmadan 429.
    """
    if request.url.path.startswith("/api/"):
        try:
            ensure_same_site_write(request)
            if request.method == "POST" and request.url.path == UPLOAD_PATH:
                ensure_upload_room(request.state.session_id, get_client_ip(request))
        except AppError as error:
            return handle_app_error(request, error)
    return await call_next(request)


# Son eklenen en dışta çalışır. Gövde sınırı oturum ara katmanının içinde kalmalı: dışında kalırsa onun görev
# grubu hatayı sarar ve FastAPI 413 yerine 400 döndürür. guard_api_writes oturumu kullandığı için attach_session'ın içinde
app.add_middleware(RequestBodyLimit)
app.middleware("http")(guard_api_writes)
app.middleware("http")(attach_session)
app.add_middleware(SecurityHeaders)


@app.exception_handler(AppError)
def handle_app_error(request: Request, error: AppError) -> JSONResponse:
    """Uygulama hatasını HTTP cevabına çevirir: detail kullanıcıya gösterilen metin, code sabit anahtar."""
    status_code: int = next(STATUS_BY_ERROR[cls] for cls in type(error).__mro__ if cls in STATUS_BY_ERROR)
    if isinstance(error, ExternalServiceError):
        logger.warning(f"Dış servis hatası ({request.url.path}): {error}")
    return JSONResponse(
        status_code=status_code,
        content={
            "detail": get_message(error.message_key, get_ui_language(request), **error.params),
            "code": error.message_key,
        },
    )


@app.exception_handler(RequestValidationError)
def handle_validation_error(request: Request, error: RequestValidationError) -> Response:
    """
    FastAPI'nin 422 cevabıyla aynı gövde; hatalı girdi geri yazılırken ASCII kaçışlı yazılır. Tek surrogate içeren girdi
    (şemada reddedilir) UTF-8'e kodlanamadığı için varsayılan cevap 500'e dönüyordu.
    """
    body: str = json.dumps({"detail": jsonable_encoder(error.errors())}, ensure_ascii=True)
    return Response(content=body, status_code=422, media_type="application/json")


@app.exception_handler(BodyTooLargeError)
def handle_body_too_large(request: Request, error: BodyTooLargeError) -> JSONResponse:
    """Sınırı aşan istek gövdesinin hatasını diğer uygulama hatalarıyla aynı biçimde döndürür."""
    return handle_app_error(request, error.app_error)


app.include_router(document_router)
app.include_router(chat_router)
app.include_router(legal_router)
app.include_router(session_router)
# PDF.js dosya türleri: bazı sistemlerde .mjs düz metin sayılır ve tarayıcı modülü çalıştırmaz
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("application/wasm", ".wasm")
# Arayüz dosyaları /static altında; /api/* adresleriyle çakışmaz
app.mount("/static", StaticFiles(directory=settings.STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def read_root() -> FileResponse:
    """Arayüzün ana sayfasını (static/index.html) döndürür."""
    return FileResponse(os.path.join(settings.STATIC_DIR, "index.html"))
