# DOSYA YOLU: models/schemas.py
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    doc_ids: list[str] = Field(
        ...,
        min_length=1,
        description="Sohbete dahil edilen kaynaklarin (PDF, YouTube, Web) doc_id listesi."
    )
    message: str
    session_id: Optional[str] = None
    mode: Literal["general", "legal"] = "general"
    enable_web_verify: bool = False


class ModelAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Alan sırası önemli: model JSON'u yukarıdan aşağı yazar; önce alıntıyı bulur, cevabı ona dayandırır.
    evidence: list[str] = Field(
        ...,
        description="Verbatim quotes copied character for character from SOURCE CHUNKS. "
        "At most 3. Empty list if nothing is related."
    )
    document_answer: str = Field(
        ...,
        description="Turkish answer based only on evidence. Empty string if evidence is empty."
    )
    explanation: str = Field(
        ...,
        description="Optional Turkish general knowledge that is not in the documents. "
        "Empty string if not needed."
    )


class DocumentStatusResponse(BaseModel):
    doc_id: str
    title: str
    source_type: str
    status: Literal["processing", "ready", "failed"]  # settings.DOC_STATUS_* değerleri
    error_message: Optional[str] = None
    page_count: Optional[int] = None
    chunk_count: Optional[int] = None
