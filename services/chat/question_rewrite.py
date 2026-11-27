import logging

import groq
import httpx
from pydantic import ValidationError

from agents.prompts import format_message_lines, get_question_route_prompt
from core.config import settings
from models.schemas import QuestionRoute
from services.llm_service import LLMOutputTruncatedError, call_groq

logger = logging.getLogger(__name__)


def route_question(message: str, recent_messages: list[dict]) -> QuestionRoute:
    """
    Sohbetin yeni mesajını son mesajlarla birlikte küçük modele gönderir; modelin verdiği
    soru türünü (intent), sohbetten bağımsız arama sorusunu (search_query) ve mesajın dilini
    (language) döndürür. Küçük model hata verirse cevabı bozmamak için mesajı olduğu gibi yeni soru
    sayar; dil boş (bilinmiyor) kalır.
    """
    history: str = "\n".join(format_message_lines(recent_messages, settings.ROUTER_MESSAGE_MAX_CHARS)) or "(none)"
    messages: list[dict] = [
        {"role": "system", "content": get_question_route_prompt()},
        {"role": "user", "content": f"RECENT MESSAGES:\n{history}\n\nNEW MESSAGE:\n{message}"},
    ]
    try:
        route: QuestionRoute = call_groq(
            messages=messages,
            model=settings.MODEL_ROUTER_QUIZ,
            response_model=QuestionRoute,
            max_completion_tokens=settings.ROUTER_MAX_COMPLETION_TOKENS,
            temperature=settings.ROUTER_TEMPERATURE,
        )
        logger.info(
            f"Soru çözümleme: intent={route.intent}, language={route.language}, search_query={route.search_query!r}"
        )
        return route
    except (groq.APIError, ValidationError, LLMOutputTruncatedError, httpx.HTTPError) as error:
        logger.warning(f"Soru çözümleme başarısız, normal aramaya geçiliyor: {error!r}")
        return QuestionRoute(intent="new_question", search_query=message, language="")


def build_search_text(message: str, search_query: str, previous_question: str | None = None) -> str:
    """
    Aramaya (embedding) gidecek metni kurar: önceki soru (verildiyse), mesaj ve yeniden yazılmış soru.
    Boş ve tekrar eden parçaları atar, kalanları " | " ile birleştirir.
    """
    parts: list[str] = [part for part in (previous_question, message, search_query) if part]
    return " | ".join(dict.fromkeys(parts))


def get_previous_chunks(recent_messages: list[dict]) -> list[dict]:
    """
    Son mesaj bir asistan cevabıysa, o cevabın kayıtlı kanıtlarından tekrarsız chunk'ları
    (doc_id, page_number, text) döndürür. Kanıt yoksa boş liste döner.
    """
    if not recent_messages or recent_messages[-1]["role"] != "assistant":
        return []

    chunks: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in recent_messages[-1]["references"].get("evidence", []):
        key: tuple[str, str] = (item["doc_id"], item["chunk_text"])
        if key in seen:
            continue
        seen.add(key)
        chunks.append({"doc_id": item["doc_id"], "page_number": item["location"], "text": item["chunk_text"]})
    return chunks
