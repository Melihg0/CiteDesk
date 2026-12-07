import logging

from agents.prompts import get_document_summary_prompt, get_summary_translation_prompt
from core.config import settings
from core.deadline import elapsed_seconds
from core.errors import ExternalServiceError
from db.documents import update_initial_summary
from models.schemas import ChatResponse, DocumentSummary, SummaryTranslation
from services.llm.budget import count_prompt_tokens
from services.llm.chain import call_llm

logger = logging.getLogger(__name__)


def select_summary_excerpts(chunks: list[dict], max_chars: int = settings.SUMMARY_MAX_INPUT_CHARS) -> str:
    """
    Belgenin chunk'larından özete girecek seçkiyi kurar. Toplam metin max_chars'ı
    aşmıyorsa hepsini alır; aşıyorsa baştan sona eşit aralıklı chunk'lar seçer (ilk ve son chunk dahil).
    Seçim yalnızca konuma bakar; model veya embedding kullanılmaz. Seçilen metinleri alt alta birleştirir.
    """
    total_chars: int = sum(len(chunk["text"]) for chunk in chunks)
    if total_chars <= max_chars:
        selected: list[dict] = chunks
    else:
        average_chars: float = total_chars / len(chunks)
        count: int = max(2, int(max_chars // average_chars))
        selected = []
        used_chars: int = 0
        for position in range(count):
            chunk: dict = chunks[round(position * (len(chunks) - 1) / (count - 1))]
            if used_chars + len(chunk["text"]) <= max_chars:
                selected.append(chunk)
                used_chars += len(chunk["text"])

    return "\n\n".join(chunk["text"] for chunk in selected)


def _build_summary_messages(title: str, chunks: list[dict]) -> list[dict]:
    """
    Özet isteğini kurar. Metnin token yoğunluğu yüksekse (tablo, rakam) istek SUMMARY_MAX_INPUT_TOKENS'a
    sığana kadar seçki küçültülür; küçülen seçki yine belgenin başından sonuna yayılır.
    """
    max_chars: int = settings.SUMMARY_MAX_INPUT_CHARS
    while True:
        excerpts: str = select_summary_excerpts(chunks, max_chars)
        messages: list[dict] = [
            {"role": "system", "content": get_document_summary_prompt()},
            {"role": "user", "content": f"DOCUMENT TITLE: {title}\n\nEXCERPTS:\n{excerpts}"},
        ]
        # İki chunk'lık yerin altına inilmez: seçki boş kalmasın
        if (
            count_prompt_tokens(messages) <= settings.SUMMARY_MAX_INPUT_TOKENS
            or max_chars <= 2 * settings.CHUNK_SIZE
        ):
            return messages
        max_chars = int(max_chars * 0.9)


def generate_initial_summary(doc_id: str, title: str, chunks: list[dict]) -> None:
    """
    Belgenin seçkisini yardımcı zincire gönderir; belgenin dilinde dönen özeti ve dilin adını
    documents tablosuna (initial_summary, summary_language) yazar.
    Model hatası (kota, ağ, şema, kesilme) belgeyi bozmaz; yalnızca log'a uyarı yazılır, özet boş kalır.
    """
    try:
        summary, _ = call_llm(
            "helper",
            _build_summary_messages(title, chunks),
            DocumentSummary,
            max_completion_tokens=settings.SUMMARY_MAX_COMPLETION_TOKENS,
            temperature=settings.SUMMARY_TEMPERATURE,
            timeout_seconds=settings.LLM_BACKGROUND_TIMEOUT_SECONDS,
        )
        update_initial_summary(doc_id, summary.summary, summary.language)
    except ExternalServiceError as error:
        logger.warning(f"Belge özeti üretilemedi (doc_id={doc_id}): {error!r}")


def translate_summaries(summaries: list[str], language: str) -> list[str]:
    """
    Verilen özetleri tek çağrıda yardımcı zincirle language diline çevirtir ve aynı sırayla döndürür.
    Model hata verirse ya da çeviri sayısı tutmazsa özetleri çevirmeden döndürür.
    """
    numbered: str = "\n\n".join(f"{index}. {summary}" for index, summary in enumerate(summaries, start=1))
    messages: list[dict] = [
        {"role": "system", "content": get_summary_translation_prompt(language)},
        {"role": "user", "content": f"TEXTS:\n{numbered}"},
    ]
    if count_prompt_tokens(messages) > settings.TRANSLATE_MAX_INPUT_TOKENS:
        logger.warning(f"Özet çevirisi isteği bütçeden büyük ({len(summaries)} özet), yine de gönderiliyor")
    try:
        result, _ = call_llm(
            "helper",
            messages,
            SummaryTranslation,
            max_completion_tokens=settings.TRANSLATE_MAX_COMPLETION_TOKENS,
            temperature=settings.TRANSLATE_TEMPERATURE,
        )
    except ExternalServiceError as error:
        logger.warning(f"Özet çevrilemedi ({language}): {error!r}")
        return summaries

    if len(result.translations) != len(summaries):
        logger.warning(f"Özet çevirisi sayısı tutmadı: {len(summaries)} gönderildi, {len(result.translations)} döndü")
        return summaries
    return result.translations


def build_overview_response(documents: list[dict], language: str) -> ChatResponse | None:
    """
    Seçili belgelerin hazır ön özetlerinden "summary" durumlu bir ChatResponse kurar. Dili sorunun
    dilinden (language) farklı olan özetler çevrilir; language boşsa ya da istek uzun sürdüyse çeviri
    yapılmaz. Birden fazla
    belgede her özet başlığıyla alt alta gelir. Belgelerden biri bile özetsizse None döner
    (sohbet akışı normal aramaya devam eder).
    """
    if any(not document["initial_summary"] for document in documents):
        return None

    summaries: list[str] = [document["initial_summary"] for document in documents]
    foreign: list[int] = [
        index for index, document in enumerate(documents)
        if language and (document["summary_language"] or "").lower() != language.lower()
    ]
    if foreign and elapsed_seconds() < settings.CHAT_OPTIONAL_STEP_CUTOFF_SECONDS:
        translated: list[str] = translate_summaries([summaries[index] for index in foreign], language)
        for index, text in zip(foreign, translated):
            summaries[index] = text

    if len(documents) == 1:
        answer: str = summaries[0]
    else:
        answer = "\n\n".join(
            f"**{document['title']}**\n{summary}" for document, summary in zip(documents, summaries)
        )

    return ChatResponse(status="summary", document_answer=answer, explanation="", evidence=[])
