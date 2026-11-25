import groq
import httpx
from fastapi import APIRouter, HTTPException
from google.genai import errors as genai_errors
from pydantic import ValidationError

from agents.prompts import format_retrieved_chunks, get_chat_system_prompt
from core.config import settings
from db.sqlite_db import get_document_by_ids
from models.schemas import ChatRequest, ChatResponse, ModelAnswer
from services.chat.quote_check import build_chat_response
from services.embedding.limiter import EmbeddingRateLimitError
from services.embedding.service import CloudflareAPIError
from services.embedding.quota import EmbeddingQuotaExhaustedError
from services.llm_service import LLMOutputTruncatedError, build_chat_messages, call_groq
from services.vector.retrieval import retrieve_relevant_chunks

router = APIRouter(prefix="/api/chat", tags=["Chat"])

QUOTA_ERROR_DETAIL = "Servis şu an yoğun, lütfen sonra tekrar deneyin."
UPSTREAM_ERROR_DETAIL = "Yapay zeka servisi geçerli bir cevap üretemedi, lütfen tekrar deneyin."
NOT_FOUND_TEXT = "Belgede bu soruyu doğrudan cevaplayan bir bölüm bulamadım."
DOCUMENT_NOT_READY_DETAIL = "Seçilen belgelerden bazıları henüz hazır değil veya işlenemedi."


@router.post("", response_model=ChatResponse)
def chat_endpoint(request: ChatRequest) -> ChatResponse:
    """
    Genel sohbet uç noktasi. Seçilen belgelerden ilgili chunk'lari bulur, Groq'a gönderir,
    modelin alıntılarini chunk'larda doğrular ve kaynak gösteren cevabi döndürür.
    Servis hatalarini HTTP koduna çevirir.
    """
    if request.mode == "legal":
        raise HTTPException(status_code=400, detail="Hukuk modu henüz hazir değil.")

    documents: list[dict] = get_document_by_ids(request.doc_ids)
    if len(documents) != len(set(request.doc_ids)):
        raise HTTPException(status_code=404, detail="Seçilen kaynaklardan bazilari bulunamadi.")
    if any(doc["status"] != settings.DOC_STATUS_READY for doc in documents):
        raise HTTPException(status_code=409, detail=DOCUMENT_NOT_READY_DETAIL)

    try:
        chunks: list[dict] = retrieve_relevant_chunks(request.message, documents)
        if not chunks:
            return ChatResponse(status="not_found", document_answer=NOT_FOUND_TEXT, explanation="", evidence=[])

        messages: list[dict] = build_chat_messages(
            system_prompt=get_chat_system_prompt(),
            context=format_retrieved_chunks(chunks, documents),
            user_message=request.message,
        )
        model_answer: ModelAnswer = call_groq(
            messages=messages,
            model=settings.MODEL_RAG_CHAT,
            response_model=ModelAnswer,
            max_completion_tokens=settings.RAG_CHAT_MAX_COMPLETION_TOKENS,
            temperature=settings.RAG_CHAT_TEMPERATURE,
        )
        return build_chat_response(model_answer, chunks, documents, NOT_FOUND_TEXT)

    except (groq.RateLimitError, EmbeddingRateLimitError, EmbeddingQuotaExhaustedError):
        raise HTTPException(status_code=429, detail=QUOTA_ERROR_DETAIL)
    except genai_errors.APIError as error:
        if error.code == 429:
            raise HTTPException(status_code=429, detail=QUOTA_ERROR_DETAIL)
        raise HTTPException(status_code=502, detail=UPSTREAM_ERROR_DETAIL)
    except CloudflareAPIError as error:
        if error.cf_code in (settings.CLOUDFLARE_DAILY_LIMIT_CODE, settings.CLOUDFLARE_CAPACITY_CODE):
            raise HTTPException(status_code=429, detail=QUOTA_ERROR_DETAIL)
        raise HTTPException(status_code=502, detail=UPSTREAM_ERROR_DETAIL)
    except (ValidationError, LLMOutputTruncatedError, groq.APIError, httpx.HTTPError):
        raise HTTPException(status_code=502, detail=UPSTREAM_ERROR_DETAIL)
