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


class QuoteReferenceLLM(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_id: str = Field(
        ...,
        description="The exact doc_id of the cited source chunk as provided in the context header."
    )
    page_number: int = Field(
        ...,
        description="1-based page number, video timestamp in seconds, "
        "or web section number of the cited chunk."
    )
    exact_quote_prefix: str = Field(
        ...,
        description="Verbatim first 6 to 8 words of the cited " \
        "sentence from the source text for coordinate matching."
    )


class CitedChatResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(
        ...,
        description="Comprehensive, analytical Turkish response based on the provided chunks, "
        "ending cited sentences with [Kaynak: Kaynak_Adi - Sayfa X] or [Kaynak: Video_Adi - DK:SN]."
    )
    references: list[QuoteReferenceLLM] = Field(
        ...,
        description="List of cited sources (maximum 5). "
        "Return an empty list [] if the answer cannot be derived from the chunks."
    )


class DocumentStatusResponse(BaseModel):
    doc_id: str
    title: str
    source_type: str
    status: Literal["processing", "ready", "failed"]  # settings.DOC_STATUS_* değerleri
    error_message: Optional[str] = None
    page_count: Optional[int] = None
    chunk_count: Optional[int] = None


class EnrichedQuoteReference(QuoteReferenceLLM):
    source_title: Optional[str] = None
    source_type: Optional[str] = None
    rects: list[list[float]] = []
    page_width: Optional[float] = None
    page_height: Optional[float] = None
