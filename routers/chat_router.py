import json
import logging
import uuid

import groq
import httpx
from fastapi import APIRouter, HTTPException
from google.genai import errors as genai_errors
from pydantic import ValidationError

from agents.prompts import format_chat_memory, format_contextual_question, format_retrieved_chunks, get_chat_system_prompt
from core.config import settings
from db.sqlite_db import get_chat, get_document_by_ids, get_recent_messages, list_chats, save_chat_exchange
from models.schemas import (
    ChatHistoryMessage, ChatHistoryResponse, ChatListItem, ChatRequest, ChatResponse, ModelAnswer, QuestionRoute,
)
from services.chat.document_summary import build_overview_response
from services.chat.question_rewrite import build_search_text, get_previous_chunks, route_question
from services.chat.quote_check import build_chat_response, check_quotes
from services.embedding.limiter import EmbeddingRateLimitError
from services.embedding.service import CloudflareAPIError
from services.embedding.quota import EmbeddingQuotaExhaustedError
from services.llm_service import LLMOutputTruncatedError, build_chat_messages, call_groq
from services.vector.retrieval import retrieve_relevant_chunks

router = APIRouter(prefix="/api/chat", tags=["Chat"])
logger = logging.getLogger(__name__)

QUOTA_ERROR_DETAIL = "Servis şu an yoğun, lütfen sonra tekrar deneyin."
UPSTREAM_ERROR_DETAIL = "Yapay zeka servisi geçerli bir cevap üretemedi, lütfen tekrar deneyin."
NOT_FOUND_TEXT = "Belgede bu soruyu doğrudan cevaplayan bir bölüm bulamadım."
DOCUMENT_NOT_READY_DETAIL = "Seçilen belgelerden bazıları henüz hazır değil veya işlenemedi."
CHAT_NOT_FOUND_DETAIL = "Sohbet bulunamadı."
MESSAGE_EMPTY_DETAIL = "Mesaj boş olamaz."
MESSAGE_TOO_LONG_DETAIL = f"Mesaj çok uzun, en fazla {settings.CHAT_MESSAGE_MAX_CHARS} karakter yazabilirsiniz."
TOO_MANY_DOCUMENTS_DETAIL = f"Bir sohbette en fazla {settings.CHAT_MAX_DOCUMENTS} belge seçebilirsiniz."


def generate_answer(
    chunks: list[dict], documents: list[dict], question: str, memory: str, language: str
) -> tuple[ChatResponse, list[dict]]:
    """
    Chunk'ları, soruyu ve hafızayı büyük modele gönderir (cevap language dilinde), alıntıları doğrular.
    Kullanıcıya dönecek cevabı ve doğrulanan alıntıları döndürür.
    """
    messages: list[dict] = build_chat_messages(
        system_prompt=get_chat_system_prompt(language),
        context=format_retrieved_chunks(chunks, documents),
        user_message=question,
        memory=memory,
    )
    model_answer: ModelAnswer = call_groq(
        messages=messages,
        model=settings.MODEL_RAG_CHAT,
        response_model=ModelAnswer,
        max_completion_tokens=settings.RAG_CHAT_MAX_COMPLETION_TOKENS,
        temperature=settings.RAG_CHAT_TEMPERATURE,
    )
    verified: list[dict] = check_quotes(model_answer.evidence, chunks, documents)
    return build_chat_response(model_answer, verified, NOT_FOUND_TEXT), verified


@router.get("", response_model=list[ChatListItem])
def list_chats_endpoint() -> list[ChatListItem]:
    """Geçmiş sohbetleri (başlık = ilk soru) en yeni üstte döndürür. Modele gidilmez."""
    return [
        ChatListItem(
            chat_id=chat["chat_id"],
            title=chat["title"] or "",
            doc_ids=json.loads(chat["doc_ids_json"]),
            updated_at=chat["updated_at"],
            message_count=chat["message_count"],
        )
        for chat in list_chats(settings.CHAT_LIST_LIMIT)
    ]


@router.get("/{chat_id}", response_model=ChatHistoryResponse)
def get_chat_history_endpoint(chat_id: str) -> ChatHistoryResponse:
    """
    Bir sohbetin kayıtlı mesajlarını, asistan cevaplarının durumu, açıklaması ve kanıtlarıyla döndürür.
    Kanıtlardaki chunk metni şemada olmadığı için kullanıcıya gitmez. Sohbet yoksa 404.
    """
    chat: dict | None = get_chat(chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail=CHAT_NOT_FOUND_DETAIL)

    messages: list[dict] = get_recent_messages(chat_id, settings.CHAT_HISTORY_MAX_MESSAGES)
    return ChatHistoryResponse(
        chat_id=chat_id,
        doc_ids=json.loads(chat["doc_ids_json"]),
        messages=[
            ChatHistoryMessage(
                role=message["role"],
                content=message["content"],
                status=message["references"].get("status"),
                explanation=message["references"].get("explanation", ""),
                evidence=message["references"].get("evidence", []),
            )
            for message in messages
        ],
    )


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
    if not request.message.strip():
        raise HTTPException(status_code=400, detail=MESSAGE_EMPTY_DETAIL)
    if len(request.message) > settings.CHAT_MESSAGE_MAX_CHARS:
        raise HTTPException(status_code=400, detail=MESSAGE_TOO_LONG_DETAIL)
    if len(set(request.doc_ids)) > settings.CHAT_MAX_DOCUMENTS:
        raise HTTPException(status_code=400, detail=TOO_MANY_DOCUMENTS_DETAIL)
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
            build_overview_response(documents, route.language) if route.intent == "document_overview" else None
        )
        verified: list[dict] = []

        if response is None:
            is_follow_up: bool = route.intent == "follow_up"
            previous_question: str | None = (
                next((m["content"] for m in reversed(recent_messages) if m["role"] == "user"), None)
                if is_follow_up else None
            )
            question: str = (
                format_contextual_question(request.message, route.search_query) if is_follow_up else request.message
            )
            search_text: str = build_search_text(request.message, route.search_query, previous_question)

            # Belge seçimi sohbet sırasında değişebilir: yalnızca şu an seçili belgelerin önceki chunk'ları kullanılır
            chunks: list[dict] = [
                chunk for chunk in (get_previous_chunks(recent_messages) if is_follow_up else [])
                if chunk["doc_id"] in request.doc_ids
            ]
            used_previous_chunks: bool = bool(chunks)
            if not chunks:
                chunks = retrieve_relevant_chunks(search_text, documents)

            if chunks:
                response, verified = generate_answer(chunks, documents, question, memory, route.language)
            else:
                response = ChatResponse(status="not_found", document_answer=NOT_FOUND_TEXT, explanation="", evidence=[])

            # Devam sorusu önceki chunk'larla cevapsız kaldıysa belgede bir kez aranır; olmazsa ilk cevap korunur
            if used_previous_chunks and response.status == "not_found":
                logger.info("Devam sorusu cevapsız kaldı, belgede aranıyor")
                try:
                    new_chunks: list[dict] = retrieve_relevant_chunks(search_text, documents)
                    if new_chunks:
                        retry_response, retry_verified = generate_answer(
                            new_chunks, documents, question, memory, route.language
                        )
                        if retry_response.status == "found":
                            response, verified = retry_response, retry_verified
                except (
                    groq.APIError, genai_errors.APIError, CloudflareAPIError, EmbeddingRateLimitError,
                    EmbeddingQuotaExhaustedError, ValidationError, LLMOutputTruncatedError, httpx.HTTPError,
                ) as error:
                    logger.warning(f"Yedek arama başarısız, ilk cevap dönülüyor: {error!r}")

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
