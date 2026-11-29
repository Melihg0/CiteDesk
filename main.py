import logging
import os
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager
from core.config import settings
from db.sqlite_db import init_sqlite, fail_stale_processing_documents
from db.qdrant_db import init_qdrant
from routers.document_router import router as document_router, processing_executor
from routers.chat_router import router as chat_router

PROCESSING_INTERRUPTED_DETAIL = "Sunucu yeniden başladığı için belge işlenemedi, lütfen tekrar yükleyin."

logging.basicConfig(level=logging.INFO)  # uygulama loglarını (embedding/limiter vb.) terminalde göster
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_sqlite()
    stale_count: int = fail_stale_processing_documents(PROCESSING_INTERRUPTED_DETAIL)
    if stale_count:
        logger.warning(f"{stale_count} belge 'işleniyor' durumunda kalmıştı, 'hata' yapıldı.")
    init_qdrant()
    yield
    # Kapanış: sırada bekleyen yükleme işleri iptal edilir (açılışta 'failed' olurlar); çalışan işler bitene kadar süreç kapanmaz
    processing_executor.shutdown(wait=False, cancel_futures=True)
    logger.info("Sırada bekleyen belge işleri iptal edildi.")

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    lifespan=lifespan
)
app.include_router(document_router)
app.include_router(chat_router)
# Arayüz dosyaları /static altında; /api/* adresleriyle çakışmaz
app.mount("/static", StaticFiles(directory=settings.STATIC_DIR), name="static")

@app.get("/", include_in_schema=False)
def read_root() -> FileResponse:
    """Arayüzün ana sayfasını (static/index.html) döndürür."""
    return FileResponse(os.path.join(settings.STATIC_DIR, "index.html"))

