import logging
import re

from agents.prompts import format_message_lines, get_question_route_prompt
from core.config import settings
from core.errors import ExternalServiceError
from models.schemas import BasicQuestionRoute, QuestionRoute
from services.llm.budget import count_prompt_tokens
from services.llm.chain import call_llm

logger = logging.getLogger(__name__)

LANGUAGE_NAME = re.compile(r"[A-Za-z][A-Za-z ()-]*")   # İngilizce dil adı: "Turkish", "Chinese (Simplified)"


def route_question(
    message: str, recent_messages: list[dict], use_web: bool = False, summary: str = ""
) -> QuestionRoute:
    """
    Sohbetin yeni mesajını son mesajlarla (ve varsa eski konuşmanın özetiyle) birlikte yardımcı zincire gönderir; özet
    yalnızca eski bir konuya geri dönen mesajı ("ilk sorduğum şey") çözmek içindir. Modelin verdiği
    soru türünü (intent), sohbetten bağımsız arama sorusunu (search_query), mesajın dilini
    (language) ve web araması gerekiyorsa arama sorgusunu (web_query) döndürür. use_web kapalıyken model web_query
    alanı olmayan şemayla cevap verir (istek web özelliğinden önceki haliyle aynıdır) ve web_query boş kalır. Küçük model hata verirse cevabı bozmamak için mesajı olduğu gibi yeni soru
    sayar; dil ve web_query boş kalır.
    """
    messages: list[dict] = _build_route_messages(message, recent_messages, use_web, summary)
    try:
        reply, _ = call_llm(
            "helper",
            messages,
            QuestionRoute if use_web else BasicQuestionRoute,
            max_completion_tokens=settings.ROUTER_MAX_COMPLETION_TOKENS,
            temperature=settings.ROUTER_TEMPERATURE,
        )
        route: QuestionRoute = _clean_route(QuestionRoute(**{"web_query": "", **reply.model_dump()}))
        logger.info(
            f"Soru çözümleme: intent={route.intent}, language={route.language}, "
            f"web_query={route.web_query[:settings.LOG_QUESTION_MAX_CHARS]!r}, "
            f"search_query={route.search_query[:settings.LOG_QUESTION_MAX_CHARS]!r}"
        )
        return route
    except ExternalServiceError as error:
        logger.warning(f"Soru çözümleme başarısız, normal aramaya geçiliyor: {error!r}")
        return QuestionRoute(intent="new_question", search_query=message, language="", web_query="")


def _clean_route(route: QuestionRoute) -> QuestionRoute:
    """
    Modelin yazdığı ve kullanıcı mesajından etkilenebilen alanları sınırlar: dil adı cevap prompt'una girer, kısa ve yalnızca
    harfli değilse boş sayılır (cevap sorunun diliyle yazılır); web sorgusu tek satıra indirilip kısaltılır.
    """
    language: str = route.language.strip()
    if len(language) > settings.ROUTER_LANGUAGE_MAX_CHARS or not LANGUAGE_NAME.fullmatch(language):
        language = ""
    web_query: str = " ".join(route.web_query.split())[:settings.ROUTER_WEB_QUERY_MAX_CHARS]
    return route.model_copy(update={"language": language, "web_query": web_query})


def _build_route_messages(
    message: str, recent_messages: list[dict], use_web: bool = False, summary: str = ""
) -> list[dict]:
    """
    Soru çözümleme isteğini kurar. Özet varsa istek ROUTER_MAX_INPUT_TOKENS + ROUTER_SUMMARY_EXTRA_TOKENS bütçesine
    önce özetle (önceki mesajlar kısaltılarak) sığdırılır; sığmazsa özetsiz kurulur. Özetsiz istekte bütçe
    ROUTER_MAX_INPUT_TOKENS: önceki mesajlar önce kısaltılır, sonra çıkarılır; yeni mesaj olduğu gibi kalır.
    """
    full, short = settings.ROUTER_MESSAGE_MAX_CHARS, settings.ROUTER_SHORT_MESSAGE_MAX_CHARS
    attempts: list[tuple[int, str]] = ([(full, summary), (short, summary)] if summary else []) + [(full, ""), (short, ""), (0, "")]
    for max_chars, used_summary in attempts:
        lines: list[str] = format_message_lines(recent_messages, max_chars) if max_chars else []
        history: str = "\n".join(lines) or "(none)"
        content: str = f"RECENT MESSAGES:\n{history}\n\nNEW MESSAGE:\n{message}"
        if used_summary:
            content = f"EARLIER CONVERSATION SUMMARY:\n{used_summary}\n\n{content}"
        messages: list[dict] = [
            {"role": "system", "content": get_question_route_prompt(use_web, with_summary=bool(used_summary))},
            {"role": "user", "content": content},
        ]
        budget: int = settings.ROUTER_MAX_INPUT_TOKENS + (settings.ROUTER_SUMMARY_EXTRA_TOKENS if used_summary else 0)
        if count_prompt_tokens(messages) <= budget:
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
