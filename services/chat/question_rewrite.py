import logging

from agents.prompts import format_message_lines, get_question_route_prompt
from core.config import settings
from core.errors import ExternalServiceError
from models.schemas import QuestionRoute
from services.llm.budget import count_prompt_tokens
from services.llm.chain import call_llm

logger = logging.getLogger(__name__)


def route_question(message: str, recent_messages: list[dict]) -> QuestionRoute:
    """
    Sohbetin yeni mesajını son mesajlarla birlikte yardımcı zincire gönderir; modelin verdiği
    soru türünü (intent), sohbetten bağımsız arama sorusunu (search_query) ve mesajın dilini
    (language) döndürür. Küçük model hata verirse cevabı bozmamak için mesajı olduğu gibi yeni soru
    sayar; dil boş (bilinmiyor) kalır.
    """
    messages: list[dict] = _build_route_messages(message, recent_messages)
    try:
        route, _ = call_llm(
            "helper",
            messages,
            QuestionRoute,
            max_completion_tokens=settings.ROUTER_MAX_COMPLETION_TOKENS,
            temperature=settings.ROUTER_TEMPERATURE,
        )
        logger.info(
            f"Soru çözümleme: intent={route.intent}, language={route.language}, "
            f"search_query={route.search_query[:settings.LOG_QUESTION_MAX_CHARS]!r}"
        )
        return route
    except ExternalServiceError as error:
        logger.warning(f"Soru çözümleme başarısız, normal aramaya geçiliyor: {error!r}")
        return QuestionRoute(intent="new_question", search_query=message, language="")


def _build_route_messages(message: str, recent_messages: list[dict]) -> list[dict]:
    """
    Soru çözümleme isteğini kurar. ROUTER_MAX_INPUT_TOKENS aşılırsa önceki mesajlar önce kısaltılır,
    sonra çıkarılır; yeni mesaj olduğu gibi kalır.
    """
    history_limits: tuple[int, ...] = (settings.ROUTER_MESSAGE_MAX_CHARS, settings.ROUTER_SHORT_MESSAGE_MAX_CHARS, 0)
    for max_chars in history_limits:
        lines: list[str] = format_message_lines(recent_messages, max_chars) if max_chars else []
        history: str = "\n".join(lines) or "(none)"
        messages: list[dict] = [
            {"role": "system", "content": get_question_route_prompt()},
            {"role": "user", "content": f"RECENT MESSAGES:\n{history}\n\nNEW MESSAGE:\n{message}"},
        ]
        if count_prompt_tokens(messages) <= settings.ROUTER_MAX_INPUT_TOKENS:
            break
    return messages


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
