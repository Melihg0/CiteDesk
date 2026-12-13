"""
Hukuk analizi: istekte kontrol ve sıraya alma, arka planda belgenin metnini okuma, modele gönderme (Gemini'ye belgenin
tamamı, Groq yedeğine bir kısmı), alıntı kontrolü ve kullanıcıya gidecek biçim. Analiz, kendisiyle açılan hukuk
sohbetine bağlı saklanır.
"""
import functools
import json
import logging
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

from agents.prompts import format_legal_document, get_legal_analysis_prompt
from core.config import settings
from core.errors import ConflictError, ExternalServiceError, InvalidInputError, NotFoundError, TooManyRequestsError
from core.messages import decode_message, encode_message
from db.legal import (
    count_processing_analyses,
    create_legal_chat,
    fail_legal_analysis,
    find_active_analysis,
    fail_stale_legal_analyses,
    finish_legal_analysis,
    get_legal_analysis,
    is_legal_analysis_processing,
)
from models.schemas import LegalAnalysis
from services.chat.quote_check import check_quotes, normalize_text
from services.llm.budget import count_prompt_tokens
from services.llm.chain import call_llm, provider_of
from services.session.limits import AnalysisTicket, refund_failed_analysis, reserve_analysis
from services.sources.library import get_document
from services.vector.qdrant import get_document_chunks
from services.vector.retrieval import retrieve_relevant_chunks

logger = logging.getLogger(__name__)

# Analizler kendi tek işlik sırasında çalışır (yükleme sırasından ayrı): aynı anda tek analiz
analysis_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="legal-analysis")
# Sınır kontrolü ile analiz kaydının açılışı arasına başka analiz girmesin (tek worker: süreç içi kilit yeter)
_start_lock = threading.Lock()

_SEVERITY_ORDER: dict[str, int] = {"high": 0, "medium": 1, "low": 2}
_ELLIPSIS: re.Pattern = re.compile(r"\.{3,}|…")
# Arayüz dili kodu -> modele giden dil adı
_LANGUAGE_NAMES: dict[str, str] = {"tr": "Turkish", "en": "English"}


def validate_analysis_request(doc_id: str, session_id: str) -> dict:
    """
    Analizden önceki kontroller: belge oturumun mu (değilse 404), türü PDF ya da web sayfası mı (400), hazır mı (409).
    Belgenin kaydını döndürür.
    """
    document: dict = get_document(doc_id, session_id)
    if document["source_type"] not in settings.LEGAL_SOURCE_TYPES:
        raise InvalidInputError("legal_source_unsupported")
    if document["status"] != settings.DOC_STATUS_READY:
        raise ConflictError("documents_not_ready")
    return document


def _ensure_analysis_room(session_id: str) -> None:
    """Oturumun bitmemiş analizi varsa ya da analiz sırası doluysa TooManyRequestsError."""
    if count_processing_analyses(session_id) >= settings.LEGAL_MAX_PENDING_PER_SESSION:
        raise TooManyRequestsError("legal_analysis_running")
    if count_processing_analyses() >= settings.LEGAL_MAX_PENDING_ANALYSES:
        raise TooManyRequestsError("legal_queue_full")


def start_analysis(document: dict, session_id: str, client_ip: str, language: str) -> dict:
    """
    Belgenin oturumda hazır ya da işlenen bir analizi varsa onu (hak harcamadan, already_exists=True) döndürür. Yoksa
    oturumun ve genel analiz hakkından birini ayırır, hukuk sohbetini ve 'processing' durumundaki analiz kaydını açar ve
    analizi sıraya verir. language analizin yazılacağı arayüz dilidir ("tr" / "en"). Oturumun işlenen analizi varsa ya da
    sıra doluysa TooManyRequestsError (hak harcanmaz); hak yoksa TooManyRequestsError. Sohbet kimliğini ve durumu döndürür.
    """
    chat_id: str = str(uuid.uuid4())
    with _start_lock:   # kontrol, hak ayırma ve kayıt arasına başka analiz girmesin (çift tıklama tek analiz açar)
        existing: dict | None = find_active_analysis(session_id, document["doc_id"])
        if existing is not None:
            return {
                "chat_id": existing["chat_id"], "doc_id": document["doc_id"], "status": existing["status"],
                "already_exists": True,
            }
        _ensure_analysis_room(session_id)
        with reserve_analysis(session_id, client_ip) as ticket:
            create_legal_chat(chat_id, session_id, document["doc_id"], language)
            analysis_executor.submit(run_analysis, chat_id, document, language, ticket)
    return {"chat_id": chat_id, "doc_id": document["doc_id"], "status": settings.DOC_STATUS_PROCESSING, "already_exists": False}


def run_analysis(chat_id: str, document: dict, language: str, ticket: AnalysisTicket | None = None) -> None:
    """
    Arka plan işi: belgenin bütün chunk'larını okur, analizi üretir, alıntıları doğrular ve sonucu yazar. Sohbet ya da
    belge bu sırada silindiyse sonuç yazılmaz; sırada beklerken silindiyse hiç başlamaz (modele gidilmez ve analiz hakkı
    geri verilir). Hata olursa analiz 'failed' olur ve analiz hakkı geri verilir; ham hata yalnızca log'a gider.
    """
    if not is_legal_analysis_processing(chat_id):
        logger.info(f"Analiz sırada beklerken sohbet ya da belge silinmiş, başlatılmadı (chat_id={chat_id})")
        refund_failed_analysis(ticket)
        return
    try:
        chunks: list[dict] = get_document_chunks(document["doc_id"], document["qdrant_collection"])
        if not chunks:
            raise NotFoundError("sources_not_found")   # belge analiz sırada beklerken silinmiş
        result, partial, model = generate_analysis(document, chunks, _LANGUAGE_NAMES.get(language, "Turkish"))
        if not finish_legal_analysis(chat_id, result, partial, model):
            logger.info(f"Analiz bitti ama sohbet ya da belge silinmiş, sonuç atıldı (chat_id={chat_id})")
    except Exception as error:
        logger.exception(f"Hukuk analizi yapılamadı (chat_id={chat_id})")
        try:
            fail_legal_analysis(chat_id, _encode_analysis_failure(error))
        finally:
            refund_failed_analysis(ticket)


def _encode_analysis_failure(error: Exception) -> str:
    """Analiz hatasının kayda yazılacak mesajı (anahtar); metin okunurken arayüz dilinde üretilir."""
    if isinstance(error, NotFoundError):
        return encode_message(error.message_key)
    if isinstance(error, ExternalServiceError):
        return encode_message("legal_analysis_unavailable")
    return encode_message("legal_analysis_failed")


def generate_analysis(document: dict, chunks: list[dict], language: str) -> tuple[dict, bool, str]:
    """
    Analizi hukuk zincirine gönderir. Her sağlayıcıya belgenin tamamı, sağlayıcının chunk bütçesini aşıyorsa
    build_partial_chunks'ın seçtiği kısım gider (Gemini'de belgenin tamamı çoğu zaman sığar, Groq'ta çoğu zaman
    sığmaz). Analiz, cevabı yazan modele belgenin bir kısmı gittiyse kısmidir. Alıntılar o modele giden chunk'larda
    doğrulanır. (kaydedilecek sonuç, kısmi mi, model) döndürür.
    """
    document_tokens: int = count_prompt_tokens([{"content": "\n\n".join(chunk["text"] for chunk in chunks)}])

    @functools.cache
    def build(provider: str) -> tuple[list[dict], list[dict]]:
        """Sağlayıcının isteğini ve ona giden chunk'ları bir kez kurar."""
        budget: int = settings.LEGAL_CHUNK_TOKENS[provider]
        sent: list[dict] = chunks if document_tokens <= budget else build_partial_chunks(document, chunks, budget)
        partial: bool = len(sent) < len(chunks)
        messages: list[dict] = [
            {"role": "system", "content": get_legal_analysis_prompt(language, partial)},
            {"role": "user", "content": format_legal_document(document["title"], sent, document["source_type"])},
        ]
        return messages, sent

    analysis, model = call_llm(
        "legal",
        lambda provider: build(provider)[0],
        LegalAnalysis,
        max_completion_tokens={
            "gemini": settings.LEGAL_GEMINI_MAX_COMPLETION_TOKENS, "groq": settings.LEGAL_GROQ_MAX_COMPLETION_TOKENS
        },
        temperature=settings.LEGAL_TEMPERATURE,
        timeout_seconds=settings.LEGAL_TIMEOUT_SECONDS,
        thinking_allowance_tokens=settings.LEGAL_GEMINI_THINKING_ALLOWANCE_TOKENS,
    )
    sent: list[dict] = build(provider_of(model))[1]
    return verify_analysis(analysis, sent, document), len(sent) < len(chunks), model


def build_partial_chunks(document: dict, chunks: list[dict], max_tokens: int) -> list[dict]:
    """
    Belge bütçeye sığmadığında modele gidecek kısım: ilk ve son chunk'lar ile belgenin dilinde risk aramasının en
    iyileri, max_tokens içinde. Arama yapılamazsa (embedding/Qdrant hatası) yalnızca baştan ve sondan seçilir.
    """
    query: str = settings.LEGAL_RISK_QUERIES.get(document.get("summary_language") or "", settings.LEGAL_RISK_QUERIES["English"])
    try:
        ranked: list[dict] = retrieve_relevant_chunks(query, [document])
    except ExternalServiceError as error:
        logger.warning(f"Hukuk analizinin risk araması yapılamadı, baştan ve sondan seçiliyor: {error!r}")
        ranked = []
    return select_partial_chunks(chunks, ranked, max_tokens)


def select_partial_chunks(chunks: list[dict], ranked: list[dict], max_tokens: int) -> list[dict]:
    """
    Groq yedeği için belgenin bir kısmını seçer: önce ilk chunk, son chunk ve ikinci chunk (taraflar ve imza/yetki
    maddeleri), sonra ranked sırasıyla risk aramasının en iyileri; toplamı max_tokens'ı aşmayan chunk'lar eklenir,
    sığmayan atlanır. chunks belge sırasındadır (chunk_index); ranked aynı chunk'lardan seçilmiş, en iyiden kötüye
    sıralı listedir. Seçilenleri belge sırasıyla döndürür.
    """
    if not chunks:
        return []
    by_index: dict[int, dict] = {chunk["chunk_index"]: chunk for chunk in chunks}
    candidates: list[int] = [chunks[0]["chunk_index"], chunks[-1]["chunk_index"]]
    candidates += [chunk["chunk_index"] for chunk in chunks[1:2]]
    candidates += [chunk["chunk_index"] for chunk in ranked if chunk.get("chunk_index") in by_index]

    chosen: set[int] = set()
    used: int = 0
    for index in candidates:
        if index in chosen:
            continue
        tokens: int = count_prompt_tokens([{"content": by_index[index]["text"]}])
        if used + tokens <= max_tokens:
            chosen.add(index)
            used += tokens
    return [by_index[index] for index in sorted(chosen)]


def verify_analysis(analysis: LegalAnalysis, sent_chunks: list[dict], document: dict) -> dict:
    """
    Modelin analizini saklanacak biçime çevirir: adet sınırları uygulanır, bayraklar önem derecesine göre sıralanır,
    skor 0–100'e sıkıştırılır. Her maddenin alıntısı modele giden chunk'larda aranır; bulunursa konumu (sayfa, bölüm)
    ve chunk'ta eşleşen metin eklenir, bulunamazsa madde "doğrulanamadı" işaretiyle kalır.
    """
    documents: list[dict] = [document]

    def source(quote: str) -> dict:
        found: dict | None = next(iter(check_quotes([quote], sent_chunks, documents, 1)), None)
        if found is None and _ELLIPSIS.search(quote):
            found = _check_elided_quote(quote, sent_chunks, documents)
        if found is None:
            return {"quote": quote, "verified": False, "location": None, "match_text": ""}
        return {"quote": quote, "verified": True, "location": found["location"], "match_text": found["match_text"]}

    flags = sorted(analysis.red_flags, key=lambda flag: _SEVERITY_ORDER[flag.severity])
    return {
        "parties": [party.model_dump() for party in analysis.parties[:settings.LEGAL_MAX_PARTIES]],
        "summary": analysis.summary,
        "risk_score": min(100, max(0, analysis.risk_score)),
        "key_clauses": [
            {"title": item.title, "explanation": item.explanation, **source(item.quote)}
            for item in analysis.key_clauses[:settings.LEGAL_MAX_KEY_CLAUSES]
        ],
        "red_flags": [
            {"title": item.title, "severity": item.severity, "against_party": item.against_party,
             "explanation": item.explanation, **source(item.quote)}
            for item in flags[:settings.LEGAL_MAX_RED_FLAGS]
        ],
        "negotiable_terms": [
            {"suggested_change": item.suggested_change, **source(item.quote)}
            for item in analysis.negotiable_terms[:settings.LEGAL_MAX_NEGOTIABLE_TERMS]
        ],
    }


def _check_elided_quote(quote: str, chunks: list[dict], documents: list[dict]) -> dict | None:
    """
    Üç noktayla kısaltılmış alıntıyı doğrular: alıntı üç noktalardan bölünür, kısa parçalar atılır, kalan parçaların
    hepsi (normalize edilmiş haliyle, birebir) aynı chunk'ta geçiyorsa en uzun parçanın o chunk'taki sonucu döner
    (konum ve eşleşen metin). Kalan parçaların toplamı bulanık eşleşme sınırından kısaysa ya da parçalar tek chunk'ta
    toplanmıyorsa None.
    """
    segments: list[str] = [
        normalize_text(segment) for segment in _ELLIPSIS.split(quote)
        if len(normalize_text(segment)) >= settings.QUOTE_MIN_CHARS
    ]
    if sum(len(segment) for segment in segments) < settings.QUOTE_FUZZY_MIN_CHARS:
        return None
    for chunk in chunks:
        chunk_text: str = normalize_text(chunk["text"])
        if all(segment in chunk_text for segment in segments):
            found: list[dict] = check_quotes([max(segments, key=len)], [chunk], documents, 1)
            return found[0] if found else None
    return None


def get_analysis_view(chat_id: str, session_id: str, language: str) -> dict:
    """
    Hukuk sohbetinin analizini kullanıcıya gidecek biçimde döndürür: durum, analiz dili, kısmi mi, hata metni
    (language dilinde) ve analiz. Aynı analizle açılmış sonraki sohbetler de aynı analizi görür. Risk skoru sayı olarak
    dönmez; config eşiklerine göre renk düzeyi (risk_level) döner. Analiz yoksa ya da başka oturumunsa NotFoundError.
    """
    record: dict | None = get_legal_analysis(chat_id, session_id)
    if record is None:
        raise NotFoundError("legal_analysis_not_found")
    view: dict = {
        "chat_id": record["chat_id"],
        "doc_id": record["doc_id"],
        "status": record["status"],
        "language": record["language"],
        "partial": bool(record["partial"]),
        "error_message": decode_message(record["error_message"], language) if record["error_message"] else None,
        "analysis": None,
    }
    if record["result_json"]:
        result: dict = json.loads(record["result_json"])
        view["analysis"] = {**result, "risk_level": risk_level(result["risk_score"])}
    return view


def risk_level(score: int) -> str:
    """Risk skorunu arayüzdeki renk düzeyine çevirir ("low" / "medium" / "high"; eşikler config'te)."""
    if score >= settings.LEGAL_RISK_HIGH_FROM:
        return "high"
    if score >= settings.LEGAL_RISK_MEDIUM_FROM:
        return "medium"
    return "low"


def format_analysis_brief(chat_id: str, session_id: str, doc_id: str) -> str:
    """
    Hukuk sohbetinin modellerine giden analizin kısa hali: taraflar, her bayrağın önemi, başlığı ve tek satırı, kilit
    madde başlıkları. Kayıtlı sonuçtan kodla kurulur (model çağrısı yok); LEGAL_BRIEF_MAX_TOKENS'ı aşarsa satırlar
    kısaltılır. Sohbet henüz kaydedilmemiş olabilir (aynı analizle açılan yeni sohbetin ilk sorusu): analiz belgeden bulunur.
    Analiz hazır değilse boş metin.
    """
    record: dict | None = get_legal_analysis(chat_id, session_id, doc_id)
    if record is None or not record["result_json"]:
        return ""
    result: dict = json.loads(record["result_json"])
    line_chars: int = settings.LEGAL_BRIEF_LINE_MAX_CHARS
    while True:
        brief: str = _brief_text(result, line_chars, bool(record["partial"]))
        if count_prompt_tokens([{"content": brief}]) <= settings.LEGAL_BRIEF_MAX_TOKENS or line_chars <= 40:
            return brief
        line_chars -= 20


def _brief_text(result: dict, line_chars: int, partial: bool) -> str:
    """Kısa analiz metni; her serbest metin alanı line_chars karakterle sınırlı."""

    def cut(text: str) -> str:
        text = " ".join(text.split())
        return text if len(text) <= line_chars else text[:line_chars].rsplit(" ", 1)[0] + "..."

    lines: list[str] = [
        "CONTRACT ANALYSIS (context only: an earlier automated review of this document; not a source of quotes"
        + ("; it covered only part of the document" if partial else "") + "):",
        "Parties: " + "; ".join(f"{cut(p['name'])} ({cut(p['role'])})" for p in result["parties"]),
        "Red flags:",
    ]
    lines += [
        f"{number}. [{flag['severity']}] {cut(flag['title'])}: {cut(flag['explanation'])} (against {cut(flag['against_party'])})"
        for number, flag in enumerate(result["red_flags"], start=1)
    ]
    lines.append("Key clauses: " + "; ".join(cut(clause["title"]) for clause in result["key_clauses"]))
    return "\n".join(lines)


def fail_interrupted_analyses() -> int:
    """Sunucu açılışında çağrılır: önceki kapanışta yarım kalan analizleri 'failed' yapar; sayısını döndürür."""
    return fail_stale_legal_analyses(encode_message("legal_analysis_interrupted"))


def shutdown_analyses() -> None:
    """Sırada bekleyen analizleri iptal eder (açılışta 'failed' olurlar)."""
    analysis_executor.shutdown(wait=False, cancel_futures=True)
