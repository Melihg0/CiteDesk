import uuid

import groq
import httpx
from fastapi import APIRouter, HTTPException
from google.genai import errors as genai_errors
from pydantic import ValidationError

from agents.prompts import format_chat_memory, format_retrieved_chunks, get_chat_system_prompt
from core.config import settings
from db.sqlite_db import get_chat, get_document_by_ids, get_recent_messages, save_chat_exchange
from models.schemas import ChatRequest, ChatResponse, ModelAnswer, QuestionRoute
from services.chat.document_summary import build_overview_response
from services.chat.question_rewrite import get_previous_chunks, route_question
from services.chat.quote_check import build_chat_response, check_quotes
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
CHAT_NOT_FOUND_DETAIL = "Sohbet bulunamadı."
MESSAGE_TOO_LONG_DETAIL = f"Mesaj çok uzun, en fazla {settings.CHAT_MESSAGE_MAX_CHARS} karakter yazabilirsiniz."


@router.post("", response_model=ChatResponse)
def chat_endpoint(request: ChatRequest) -> ChatResponse:
    """
    Genel sohbet uç noktasi. Önce küçük model mesajin türünü belirler; "document_overview" ise
    belgelerin hazir ön özeti gösterilir, "follow_up" ise önceki cevabin chunk'lari kullanilir,
    değilse seçilen belgelerden ilgili chunk'lar aranir. Chunk'lar Groq'a gönderilir, modelin
    alıntilari doğrulanir ve kaynak gösteren cevap döndürülür. Sohbetin son mesajlari hafiza olarak eklenir, cevap hazir
    olunca soru-cevap kaydedilir. Servis hatalarini HTTP koduna çevirir; hata olursa
    hiçbir sey kaydedilmez.
    """
    if request.mode == "legal":
        raise HTTPException(status_code=400, detail="Hukuk modu henüz hazir değil.")
    if len(request.message) > settings.CHAT_MESSAGE_MAX_CHARS:
        raise HTTPException(status_code=400, detail=MESSAGE_TOO_LONG_DETAIL)
    if request.chat_id and get_chat(request.chat_id) is None:
        raise HTTPException(status_code=404, detail=CHAT_NOT_FOUND_DETAIL)

    documents: list[dict] = get_document_by_ids(request.doc_ids)
    if len(documents) != len(set(request.doc_ids)):
        raise HTTPException(status_code=404, detail="Seçilen kaynaklardan bazilari bulunamadi.")
    if any(doc["status"] != settings.DOC_STATUS_READY for doc in documents):
        raise HTTPException(status_code=409, detail=DOCUMENT_NOT_READY_DETAIL)

    chat_id: str = request.chat_id or str(uuid.uuid4())
    recent_messages: list[dict] = get_recent_messages(chat_id, settings.CHAT_MEMORY_KEEP_MESSAGES)
    memory: str = format_chat_memory(recent_messages)

    try:
        route: QuestionRoute = route_question(request.message, recent_messages)
        response: ChatResponse | None = (
            build_overview_response(documents) if route.intent == "document_overview" else None
        )
        verified: list[dict] = []

        if response is None:
            chunks: list[dict] = get_previous_chunks(recent_messages) if route.intent == "follow_up" else []
            if not chunks:
                search_text: str = (
                    request.message
                    if route.search_query == request.message
                    else f"{request.message} | {route.search_query}"
                )
                chunks = retrieve_relevant_chunks(search_text, documents)

            if chunks:
                messages: list[dict] = build_chat_messages(
                    system_prompt=get_chat_system_prompt(),
                    context=format_retrieved_chunks(chunks, documents),
                    user_message=request.message,
                    memory=memory,
                )
                model_answer: ModelAnswer = call_groq(
                    messages=messages,
                    model=settings.MODEL_RAG_CHAT,
                    response_model=ModelAnswer,
                    max_completion_tokens=settings.RAG_CHAT_MAX_COMPLETION_TOKENS,
                    temperature=settings.RAG_CHAT_TEMPERATURE,
                )
                verified = check_quotes(model_answer.evidence, chunks, documents)
                response = build_chat_response(model_answer, verified, NOT_FOUND_TEXT)
            else:
                response = ChatResponse(status="not_found", document_answer=NOT_FOUND_TEXT, explanation="", evidence=[])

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

    response.chat_id = chat_id
    save_chat_exchange(
        chat_id=chat_id,
        doc_ids=request.doc_ids,
        mode=request.mode,
        user_message=request.message,
        assistant_content=response.document_answer,
        references={
            "status": response.status,
            "explanation": response.explanation,
            "evidence": [
                {**quote.model_dump(), "chunk_text": item["chunk_text"]}
                for quote, item in zip(response.evidence, verified)
            ],
        },
    )
    return response
