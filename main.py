import logging
from fastapi import FastAPI
from contextlib import asynccontextmanager
from core.config import settings
from db.sqlite_db import init_sqlite
from db.qdrant_db import init_qdrant
from routers.document_router import router as document_router
from routers.chat_router import router as chat_router

logging.basicConfig(level=logging.INFO)  # uygulama loglarını (embedding_limiter vb.) terminalde göster

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_sqlite()
    init_qdrant()
    yield

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    lifespan=lifespan
)
app.include_router(document_router)
app.include_router(chat_router)

@app.get("/")
def read_root():
    return {"message": "Welcome to the AgentDesk API!", "version": settings.VERSION}

