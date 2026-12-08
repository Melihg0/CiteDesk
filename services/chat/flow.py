"""
Sohbet isteğinin akışı: kontroller, soru çözümleme, chunk'ları bulma, cevap üretme,
alıntı doğrulama ve kayıt.
"""
import logging
import uuid

from agents.prompts import format_contextual_question, format_conversation_summary, get_chat_system_prompt
from core.config import settings
from core.deadline import elapsed_seconds
from core.errors import ConflictError, ExternalServiceError, InvalidInputError, NotFoundError
from db.chats import (
    get_chat,
    get_chat_summary,
    get_recent_messages,
    get_unsummarized_messages,
    save_chat_exchange,
)
from db.documents import get_documents_by_ids
from models.schemas import ChatRequest, ChatResponse, ModelAnswer, QuestionRoute
from services.chat.conversation_summary import schedule_summary
from services.chat.document_summary import build_overview_response
from services.chat.prompt_builder import fit_chat_prompt
from services.chat.question_rewrite import build_search_text, get_previous_chunks, route_question
from services.chat.quote_check import add_not_found_text, build_chat_response, check_quotes
from services.chat.simplify import find_simplifiable, simplify_answer
from services.llm.chain import call_llm
from services.vector.retrieval import retrieve_relevant_chunks

logger = logging.getLogger(__name__)


def validate_chat_request(request: ChatRequest, session_id: str) -> list[dict]:
    """
    Modellere gitmeden önceki kontroller: mod, mesaj, belge sayısı, sohbetin ve belgelerin varlığı
    ve hazır olması, sadeleştirme isteniyorsa sadeleştirilecek bir cevap. Başka oturumun kaydı yokmuş gibi davranılır. request.doc_ids tekrarsız hale getirilir.
    Seçili belgelerin kayıtlarını döndürür.
    """
    if request.mode == "legal":
        raise InvalidInputError("legal_mode_unavailable")
    if not request.message.strip():
        raise InvalidInputError("message_empty")
    if len(request.message) > settings.CHAT_MESSAGE_MAX_CHARS:
        raise InvalidInputError("message_too_long", limit=settings.CHAT_MESSAGE_MAX_CHARS)
    # Aynı kimliğin binlerce tekrarı veritabanı sorgusunu patlatmasın, sohbet kaydını da şişirmesin
    request.doc_ids = list(dict.fromkeys(request.doc_ids))
    if len(request.doc_ids) > settings.CHAT_MAX_DOCUMENTS:
        raise InvalidInputError("too_many_documents", limit=settings.CHAT_MAX_DOCUMENTS)
    if request.chat_id and get_chat(request.chat_id, session_id) is None:
        raise NotFoundError("chat_not_found")

    documents: list[dict] = get_documents_by_ids(request.doc_ids, session_id)
    if len(documents) != len(request.doc_ids):
        raise NotFoundError("sources_not_found")
    if any(doc["status"] != settings.DOC_STATUS_READY for doc in documents):
        raise ConflictError("documents_not_ready")
    if request.action == "simplify" and not (
        request.chat_id and find_simplifiable(get_recent_messages(request.chat_id, 2))
    ):
        raise InvalidInputError("nothing_to_simplify")
    return documents


def answer_chat(request: ChatRequest, session_id: str, documents: list[dict], ui_language: str) -> ChatResponse:
    """
    Kontrolleri geçmiş isteği cevaplar. Sadeleştirme isteğinde soru çözümleme ve arama yapılmaz, son cevap
    yeniden anlatılır. Diğer mesajlarda önce küçük model mesajın türünü belirler; "document_overview"
    ise belgelerin hazır ön özeti gösterilir, değilse chunk'lardan cevap üretilir. Cevap modeline hafıza olarak
    eski konuşmanın özeti ve özetlenmemiş son mesajlar gider; soru çözümleme yalnızca son mesajları görür.
    Cevap hazır olunca soru-cevap kaydedilir (hata olursa hiçbir şey kaydedilmez) ve özet arka plana verilir.
    ui_language yalnızca sabit "bulunamadı" metninin dilidir; cevabın dili sorudan gelir.
    """
    chat_id: str = request.chat_id or str(uuid.uuid4())
    # Önce mesajlar, sonra özet okunur: arada arka plan özeti yazılırsa bilgi iki kez gider, kaybolmaz
    history: list[dict] = get_unsummarized_messages(chat_id, settings.CHAT_MEMORY_MAX_MESSAGES)
    summary: str = get_chat_summary(chat_id)
    logger.info(f"Sohbet hafızası: özet {'var' if summary else 'yok'}, {len(history)} ham mesaj")

    previous: tuple[str, dict] | None = find_simplifiable(history)
    response: ChatResponse | None = None
    verified: list[dict] = []
    model: str | None = None  # cevabı yazan model; hazır özette ve boş aramada yoktur
    language: str  # cevabın dili (İngilizce adı); soru çözümleme belirleyemediyse boş
    if request.action == "simplify":
        if previous is None:  # kontrolden sonra sohbete başka bir cevap yazılmış
            raise InvalidInputError("nothing_to_simplify")
        language = previous[1]["references"].get("language", "")
        response, verified, model = simplify_answer(*previous, request.doc_ids, language)
    else:
        route: QuestionRoute = route_question(request.message, history[-settings.CHAT_MEMORY_KEEP_MESSAGES:])
        language = route.language
        if route.intent == "simplify":
            # Hazır özetin chunk'ı yok: aramaya düşmek yerine özetin kendisi sadeleştirilir. Diğer cevaplarda
            # istek, önceki chunk'larla cevaplanan bir devam sorusudur
            if previous and previous[1]["references"]["status"] == "summary":
                response, verified, model = simplify_answer(*previous, request.doc_ids, language)
            else:
                route = route.model_copy(update={"intent": "follow_up"})
        elif route.intent == "document_overview":
            response = build_overview_response(documents, language)
        if response is None:
            response, verified, model = _answer_from_chunks(request, documents, route, history, summary)

    response.chat_id = chat_id
    # Cevap üretilirken silinen sohbet kayıtla geri gelmesin
    if request.chat_id and get_chat(chat_id, session_id) is None:
        raise NotFoundError("chat_not_found")
    save_chat_exchange(
        chat_id=chat_id,
        session_id=session_id,
        doc_ids=request.doc_ids,
        mode=request.mode,
        user_message=request.message,
        assistant_content=response.document_answer,
        references={
            **({"model": model} if model else {}),  # yalnızca kayıtta; kullanıcıya dönmez
            "status": response.status,
            "language": language,  # sadeleştirme aynı dilde yazabilsin
            "explanation": response.explanation,
            "evidence": [
                {**quote.model_dump(), "chunk_text": item["chunk_text"]}
                for quote, item in zip(response.evidence, verified)
            ],
        },
    )
    schedule_summary(chat_id, len(history) + 2)   # az önce kaydedilen soru ve cevap dahil
    response.document_answer = add_not_found_text(
        response.status, response.document_answer, response.explanation, ui_language
    )
    return response


def _answer_from_chunks(
    request: ChatRequest, documents: list[dict], route: QuestionRoute, history: list[dict], summary: str
) -> tuple[ChatResponse, list[dict], str | None]:
    """
    "follow_up" ise önceki cevabın chunk'larını kullanır, değilse (ya da yoksa) belgelerde arar.
    Devam sorusu önceki chunk'larla cevapsız kalırsa ve süre uygunsa belgede bir kez aranır. Cevabı,
    doğrulanan alıntıları ve cevabı yazan modeli döndürür.
    """
    is_follow_up: bool = route.intent == "follow_up"
    previous_question: str | None = (
        next((m["content"] for m in reversed(history) if m["role"] == "user"), None)
        if is_follow_up else None
    )
    question: str = (
        format_contextual_question(request.message, route.search_query) if is_follow_up else request.message
    )
    search_text: str = build_search_text(request.message, route.search_query, previous_question)

    # Belge seçimi sohbet sırasında değişebilir: yalnızca şu an seçili belgelerin önceki chunk'ları kullanılır
    chunks: list[dict] = [
        chunk for chunk in (get_previous_chunks(history) if is_follow_up else [])
        if chunk["doc_id"] in request.doc_ids
    ]
    used_previous_chunks: bool = bool(chunks)
    if not chunks:
        chunks = retrieve_relevant_chunks(search_text, documents)

    model: str | None = None
    if chunks:
        response, verified, model = generate_answer(chunks, documents, question, history, route.language, summary)
    else:
        response = ChatResponse(status="not_found", document_answer="", explanation="", evidence=[])
        verified = []

    # Devam sorusu önceki chunk'larla cevapsız kaldıysa belgede bir kez aranır; olmazsa ilk cevap korunur
    if (
        used_previous_chunks and response.status == "not_found"
        and elapsed_seconds() < settings.CHAT_OPTIONAL_STEP_CUTOFF_SECONDS
    ):
        logger.info("Devam sorusu cevapsız kaldı, belgede aranıyor")
        try:
            new_chunks: list[dict] = retrieve_relevant_chunks(search_text, documents)
            if new_chunks:
                retry_response, retry_verified, retry_model = generate_answer(
                    new_chunks, documents, question, history, route.language, summary
                )
                if retry_response.status == "found":
                    response, verified, model = retry_response, retry_verified, retry_model
        except ExternalServiceError as error:
            logger.warning(f"Yedek arama başarısız, ilk cevap dönülüyor: {error!r}")

    return response, verified, model


def generate_answer(
    chunks: list[dict], documents: list[dict], question: str, history: list[dict], language: str,
    summary: str = "",
) -> tuple[ChatResponse, list[dict], str]:
    """
    Chunk'ları, soruyu ve hafızayı (son mesajlar ve eski konuşmanın özeti) cevap zincirine gönderir
    (cevap language dilinde), alıntıları modele giden chunk'larda doğrular. Cevabı, doğrulanan alıntıları
    ve cevabı yazan modeli döndürür.
    """
    messages, sent_chunks = fit_chat_prompt(
        get_chat_system_prompt(language), chunks, documents, question, history,
        format_conversation_summary(summary),
    )
    model_answer, model = call_llm(
        "answer",
        messages,
        ModelAnswer,
        max_completion_tokens=settings.RAG_CHAT_MAX_COMPLETION_TOKENS,
        temperature=settings.RAG_CHAT_TEMPERATURE,
    )
    verified: list[dict] = check_quotes(model_answer.evidence, sent_chunks, documents)
    return build_chat_response(model_answer, verified), verified, model
