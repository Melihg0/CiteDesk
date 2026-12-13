"""
Sohbet isteğinin akışı: kontroller, soru çözümleme, chunk'ları bulma, cevap üretme,
alıntı doğrulama ve kayıt.
"""
import contextvars
import functools
import json
import logging
import uuid
from concurrent.futures import Future, ThreadPoolExecutor

from agents.prompts import (
    format_contextual_question,
    format_conversation_summary,
    get_chat_system_prompt,
    get_legal_chat_system_prompt,
)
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
from db.legal import find_active_analysis
from models.schemas import ChatRequest, ChatResponse, ModelAnswer, QuestionRoute, SourceQuote, WebModelAnswer
from services.chat.conversation_summary import schedule_summary
from services.chat.document_summary import build_overview_response
from services.chat.prompt_builder import fit_chat_prompt
from services.chat.question_rewrite import build_search_text, get_previous_chunks, route_question
from services.chat.quote_check import (
    GeneratedAnswer,
    add_not_found_text,
    build_chat_response,
    check_quotes,
    get_web_notice,
)
from services.chat.simplify import find_simplifiable, simplify_answer
from services.legal.analysis import format_analysis_brief
from services.sources.intro import intro_doc_ids
from services.llm.chain import call_llm, provider_of
from services.vector.retrieval import retrieve_relevant_chunks
from services.web_search.research import WebResearch, research_web

logger = logging.getLogger(__name__)


def validate_chat_request(request: ChatRequest, session_id: str) -> list[dict]:
    """
    Modellere gitmeden önceki kontroller: mesaj, belge sayısı, sohbetin varlığı ve modu, belgelerin varlığı
    ve hazır olması, sadeleştirme isteniyorsa sadeleştirilecek bir cevap. Hukuk sohbeti analizle açılır: ya analizle
    birlikte açılmış bir chat_id'yle sürer ya da (chat_id yoksa) belgesinin hazır analizi olan tek belgeyle yeni sohbet
    başlar; modu değişmez ve yalnızca analiz edilen belgeyle sürer. Başka oturumun kaydı yokmuş gibi
    davranılır. request.doc_ids tekrarsız hale getirilir. Seçili belgelerin kayıtlarını döndürür.
    """
    if not request.message.strip():
        raise InvalidInputError("message_empty")
    if len(request.message) > settings.CHAT_MESSAGE_MAX_CHARS:
        raise InvalidInputError("message_too_long", limit=settings.CHAT_MESSAGE_MAX_CHARS)
    # Aynı kimliğin binlerce tekrarı veritabanı sorgusunu patlatmasın, sohbet kaydını da şişirmesin
    request.doc_ids = list(dict.fromkeys(request.doc_ids))
    intro_ids: set[str] = intro_doc_ids()   # tanıtım belgeleri sınıra sayılmaz
    if sum(doc_id not in intro_ids for doc_id in request.doc_ids) > settings.CHAT_MAX_DOCUMENTS:
        raise InvalidInputError("too_many_documents", limit=settings.CHAT_MAX_DOCUMENTS)
    chat: dict | None = get_chat(request.chat_id, session_id) if request.chat_id else None
    if request.chat_id and chat is None:
        raise NotFoundError("chat_not_found")
    if request.mode == "legal" and chat is None and not (
        len(request.doc_ids) == 1 and _has_ready_analysis(session_id, request.doc_ids[0])
    ):
        raise InvalidInputError("legal_chat_requires_analysis")
    if chat is not None and chat["mode"] != request.mode:
        raise InvalidInputError("chat_mode_mismatch")
    if chat is not None and request.mode == "legal" and request.doc_ids != json.loads(chat["doc_ids_json"]):
        raise InvalidInputError("legal_chat_document_fixed")

    documents: list[dict] = get_documents_by_ids(request.doc_ids, session_id, include_shared=True)
    if len(documents) != len(request.doc_ids):
        raise NotFoundError("sources_not_found")
    if any(doc["status"] != settings.DOC_STATUS_READY for doc in documents):
        raise ConflictError("documents_not_ready")
    if request.action == "simplify" and not (
        request.chat_id and find_simplifiable(get_recent_messages(request.chat_id, 2))
    ):
        raise InvalidInputError("nothing_to_simplify")
    return documents


def _has_ready_analysis(session_id: str, doc_id: str) -> bool:
    """Oturumun belgesi için hazır bir hukuk analizi var mı."""
    analysis: dict | None = find_active_analysis(session_id, doc_id)
    return analysis is not None and analysis["status"] == settings.DOC_STATUS_READY


def answer_chat(request: ChatRequest, session_id: str, documents: list[dict], ui_language: str) -> ChatResponse:
    """
    Kontrolleri geçmiş isteği cevaplar. Sadeleştirme isteğinde soru çözümleme ve arama yapılmaz, son cevap
    yeniden anlatılır. Diğer mesajlarda önce küçük model mesajın türünü belirler; "document_overview"
    ise belgelerin hazır ön özeti gösterilir, değilse chunk'lardan (ve web araması açık ve gerekliyse web sayfalarından)
    cevap üretilir. Cevap modeline hafıza olarak
    eski konuşmanın özeti ve özetlenmemiş son mesajlar gider; soru çözümleme son mesajları ve (eski konuya dönen
    mesajı çözmek için) özeti görür.
    Cevap hazır olunca soru-cevap kaydedilir (hata olursa hiçbir şey kaydedilmez) ve özet arka plana verilir.
    ui_language yalnızca sabit "bulunamadı" metninin dilidir; cevabın dili sorudan gelir.
    """
    chat_id: str = request.chat_id or str(uuid.uuid4())
    # Önce mesajlar, sonra özet okunur: arada arka plan özeti yazılırsa bilgi iki kez gider, kaybolmaz
    history: list[dict] = get_unsummarized_messages(chat_id, settings.CHAT_MEMORY_MAX_MESSAGES)
    summary: str = get_chat_summary(chat_id)
    logger.info(f"Sohbet hafızası: özet {'var' if summary else 'yok'}, {len(history)} ham mesaj")

    previous: tuple[str, dict] | None = find_simplifiable(history)
    answer: GeneratedAnswer | None = None
    language: str  # cevabın dili (İngilizce adı); soru çözümleme belirleyemediyse boş
    if request.action == "simplify":
        if previous is None:  # kontrolden sonra sohbete başka bir cevap yazılmış
            raise InvalidInputError("nothing_to_simplify")
        language = previous[1]["references"].get("language", "")
        answer = simplify_answer(*previous, request.doc_ids, language)
    else:
        route: QuestionRoute = route_question(
            request.message, history[-settings.CHAT_MEMORY_KEEP_MESSAGES:], use_web=request.use_web, summary=summary
        )
        language = route.language
        if route.intent == "simplify":
            # Hazır özetin chunk'ı yok: aramaya düşmek yerine özetin kendisi sadeleştirilir. Diğer cevaplarda
            # istek, önceki chunk'larla cevaplanan bir devam sorusudur
            if previous and previous[1]["references"]["status"] == "summary":
                answer = simplify_answer(*previous, request.doc_ids, language)
            else:
                route = route.model_copy(update={"intent": "follow_up"})
        elif route.intent == "document_overview":
            overview: ChatResponse | None = build_overview_response(documents, language)
            if overview is not None:
                answer = GeneratedAnswer(overview, [], [], None, "")
        if answer is None:
            legal_brief: str | None = (
                format_analysis_brief(chat_id, session_id, request.doc_ids[0]) if request.mode == "legal" else None
            )
            answer = _answer_from_chunks(request, documents, route, history, summary, legal_brief)

    response: ChatResponse = answer.response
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
            **({"model": answer.model} if answer.model else {}),  # yalnızca kayıtta; kullanıcıya dönmez
            "status": response.status,
            "language": language,  # sadeleştirme aynı dilde yazabilsin
            "explanation": response.explanation,
            "evidence": _evidence_records(response.evidence, answer.verified),
            **({"web_status": answer.web_status} if answer.web_status else {}),
            **(
                {
                    "web_answer": response.web_answer,
                    "web_evidence": _evidence_records(response.web_evidence, answer.web_verified),
                }
                if response.web_answer else {}
            ),
        },
    )
    schedule_summary(chat_id, len(history) + 2)   # az önce kaydedilen soru ve cevap dahil
    response.document_answer = add_not_found_text(
        response.status, response.document_answer, response.explanation, ui_language
    )
    response.web_notice = get_web_notice(answer.web_status, ui_language)
    return response


def _evidence_records(quotes: list[SourceQuote], verified: list[dict]) -> list[dict]:
    """Kayıtta saklanacak kanıtlar: kullanıcıya giden alıntı alanları ve yalnızca kayıtta duran chunk metni."""
    return [{**quote.model_dump(), "chunk_text": item["chunk_text"]} for quote, item in zip(quotes, verified)]


def _answer_from_chunks(
    request: ChatRequest, documents: list[dict], route: QuestionRoute, history: list[dict], summary: str,
    legal_brief: str | None = None,
) -> GeneratedAnswer:
    """
    "follow_up" ise önceki cevabın chunk'larını kullanır, değilse (ya da yoksa) belgelerde arar. Web araması
    açıksa ve soru çözümleme arama gerekli bulduysa web sayfaları da bağlama girer (web araması belge aramasıyla aynı
    anda yürür; başarısız olursa cevap yalnızca belgelerden verilir). Devam sorusu önceki chunk'larla cevapsız kalırsa,
    web cevabı da yoksa ve süre uygunsa belgede bir kez aranır. legal_brief None değilse hukuk sohbetidir (hukuk
    prompt'u ve analizin kısa hali). Cevabı, doğrulanan alıntıları ve cevabı yazan modeli döndürür.
    """
    is_follow_up: bool = route.intent == "follow_up"
    question: str = (
        format_contextual_question(request.message, route.search_query) if is_follow_up else request.message
    )
    # Devam mesajı ("peki ya hızı?") başka bir şeye gönderme yapar; soru çözümlemenin bağımsız sorusu tek başına aranır
    search_text: str = (
        (route.search_query or request.message) if is_follow_up
        else build_search_text(request.message, route.search_query)
    )

    # Belge seçimi sohbet sırasında değişebilir: yalnızca şu an seçili belgelerin önceki chunk'ları kullanılır
    chunks: list[dict] = [
        chunk for chunk in (get_previous_chunks(history) if is_follow_up else [])
        if chunk["doc_id"] in request.doc_ids
    ]
    used_previous_chunks: bool = bool(chunks)
    web_search: Future[tuple[WebResearch | None, str]] | None = _start_web_research(request, route)
    if not chunks:
        chunks = _search_documents(search_text, documents)   # hata olursa arka plandaki web işi beklenmez
    web, web_status = web_search.result() if web_search else (None, "")
    if web is not None:
        chunks = chunks[:max(settings.WEB_DOC_CHUNKS.values())]   # web parçaları da aynı giriş bütçesine girer

    if chunks or web is not None:
        answer: GeneratedAnswer = generate_answer(
            chunks, documents, question, history, route.language, summary, web, legal_brief
        )
    else:
        answer = GeneratedAnswer(
            ChatResponse(status="not_found", document_answer="", explanation="", evidence=[]), [], [], None, web_status
        )

    # Devam sorusu önceki chunk'larla cevapsız kaldıysa belgede bir kez aranır; olmazsa ilk cevap korunur.
    # Web cevabı doluysa cevap zaten verilmiştir, yeniden arama yapılmaz. Bulunanların hepsi ilk cevabı yazan modele zaten
    # gittiyse (ör. belgenin tamamı gitmişti) aynı istek ikinci kez gönderilmez
    if (
        used_previous_chunks and answer.response.status == "not_found" and not answer.response.web_answer
        and elapsed_seconds() < settings.CHAT_OPTIONAL_STEP_CUTOFF_SECONDS
    ):
        logger.info("Devam sorusu cevapsız kaldı, belgede aranıyor")
        try:
            new_chunks: list[dict] = _search_documents(search_text, documents)
            if web is not None:
                new_chunks = new_chunks[:max(settings.WEB_DOC_CHUNKS.values())]
            if new_chunks and {(chunk["doc_id"], chunk["text"]) for chunk in new_chunks} <= answer.sent_chunks:
                logger.info("Aramanın bulduğu chunk'lar ilk cevabın modeline zaten gitmişti, ikinci istek gönderilmiyor")
            elif new_chunks:
                retry: GeneratedAnswer = generate_answer(
                    new_chunks, documents, question, history, route.language, summary, web, legal_brief
                )
                if retry.response.status == "found":
                    answer = retry
        except ExternalServiceError as error:
            logger.warning(f"Yedek arama başarısız, ilk cevap dönülüyor: {error!r}")

    return answer._replace(web_status=web_status) if web is None else answer


def _search_documents(search_text: str, documents: list[dict]) -> list[dict]:
    """Belgelerde arar; sağlayıcıların en büyük chunk sınırı kadar getirir (her sağlayıcı kendi sınırına indirir)."""
    return retrieve_relevant_chunks(search_text, documents, limit=max(settings.RAG_CHAT_MAX_CHUNKS.values()))


def _start_web_research(
    request: ChatRequest, route: QuestionRoute
) -> Future[tuple[WebResearch | None, str]] | None:
    """
    Web araması gerekiyorsa (_research_web) onu ayrı iş parçacığında başlatır ki belge aramasıyla aynı anda sürsün;
    istek bütçesi iş parçacığına kopyalanan bağlamla taşınır. Aranmayacaksa None döner.
    """
    if not (request.use_web and route.web_query):
        return None
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="web-research")
    try:
        return executor.submit(contextvars.copy_context().run, _research_web, request, route)
    finally:
        executor.shutdown(wait=False)   # gönderilen iş biter; iş parçacığı sonra kapanır


def _research_web(request: ChatRequest, route: QuestionRoute) -> tuple[WebResearch | None, str]:
    """
    Web araması açıksa (use_web) ve soru çözümleme arama sorgusu verdiyse web'de arar. Hukuk sohbetinde Türkçe soru
    önce resmi mevzuat sitelerinde aranır. Web araması isteğe bağlı adımdır: hata ya da süre yetersizliğinde
    (None, "unavailable") döner ve cevap yalnızca belgelerden verilir. Aranmadıysa (None, ""), arandıysa (sonuç, "used") döndürür.
    """
    if not (request.use_web and route.web_query):
        return None, ""
    official_sites: tuple[str, ...] = (
        settings.LEGAL_OFFICIAL_SITES if request.mode == "legal" and route.language == "Turkish" else ()
    )
    try:
        return research_web(route.web_query, request.message, official_sites), "used"
    except ExternalServiceError as error:
        logger.warning(f"Web araması yapılamadı, cevap yalnızca belgelerden verilecek: {error!r}")
        return None, "unavailable"


def generate_answer(
    chunks: list[dict], documents: list[dict], question: str, history: list[dict], language: str,
    summary: str = "", web: WebResearch | None = None, legal_brief: str | None = None,
) -> GeneratedAnswer:
    """
    Chunk'ları, soruyu ve hafızayı (son mesajlar ve eski konuşmanın özeti) cevap zincirine gönderir
    (cevap language dilinde). İstek her sağlayıcı için kendi bütçesiyle ayrı kurulur. web verilirse sayfa parçaları
    chunk'ların arkasına [WEB] işaretiyle eklenir ve cevap ayrıca web_evidence ve web_answer alanlarını taşır. Belge
    alıntıları cevabı yazan modele giden belge chunk'larında, web alıntıları o modele giden sayfa parçalarının tam
    metninde doğrulanır. legal_brief None değilse hukuk sohbeti prompt'u kullanılır ve analizin kısa hali (boş değilse)
    isteğin kırpılmayan sabit kısmı olur.
    """
    web_chunks: list[dict] = web.chunks if web is not None else []
    all_documents: list[dict] = documents + (web.documents if web is not None else [])
    system_prompt: str = (
        get_chat_system_prompt(language, with_web=web is not None) if legal_brief is None
        else get_legal_chat_system_prompt(language, with_web=web is not None)
    )
    summary_block: str = format_conversation_summary(summary)

    @functools.cache
    def build(provider: str) -> tuple[list[dict], list[dict]]:
        """Sağlayıcının isteğini ve ona giden chunk'ları bir kez kurar."""
        return fit_chat_prompt(
            system_prompt, chunks, all_documents, question, history, summary_block,
            provider=provider, extra_chunks=web_chunks, fixed_block=legal_brief or "",
        )

    model_answer, model = call_llm(
        "answer",
        lambda provider: build(provider)[0],
        WebModelAnswer if web is not None else ModelAnswer,
        max_completion_tokens=settings.RAG_CHAT_MAX_COMPLETION_TOKENS,
        temperature=settings.RAG_CHAT_TEMPERATURE,
    )
    sent_chunks: list[dict] = build(provider_of(model))[1]   # alıntılar yalnızca cevabı yazan modele gidenlerde aranır
    web_ids: set[str] = {chunk["doc_id"] for chunk in web_chunks}
    verified: list[dict] = check_quotes(
        model_answer.evidence, [chunk for chunk in sent_chunks if chunk["doc_id"] not in web_ids], documents
    )
    web_verified: list[dict] = (
        check_quotes(
            model_answer.web_evidence, [chunk for chunk in sent_chunks if chunk["doc_id"] in web_ids],
            web.documents, settings.WEB_QUOTE_MAX_COUNT,
        )
        if web is not None else []
    )
    return GeneratedAnswer(
        build_chat_response(model_answer, verified, web_verified), verified, web_verified, model,
        "used" if web is not None else "", frozenset((chunk["doc_id"], chunk["text"]) for chunk in sent_chunks),
    )
