import logging

import groq
import httpx
from pydantic import ValidationError

from agents.prompts import get_document_summary_prompt, get_summary_translation_prompt
from core.config import settings
from db.sqlite_db import update_initial_summary
from models.schemas import ChatResponse, DocumentSummary, SummaryTranslation
from services.llm_service import LLMOutputTruncatedError, call_groq

logger = logging.getLogger(__name__)


def select_summary_excerpts(chunks: list[dict]) -> str:
    """
    Belgenin chunk'larından özete girecek seçkiyi kurar. Toplam metin SUMMARY_MAX_INPUT_CHARS'ı
    aşmıyorsa hepsini alır; aşıyorsa baştan sona eşit aralıklı chunk'lar seçer (ilk ve son chunk dahil).
    Seçim yalnızca konuma bakar; model veya embedding kullanılmaz. Seçilen metinleri alt alta birleştirir.
    """
    total_chars: int = sum(len(chunk["text"]) for chunk in chunks)
    if total_chars <= settings.SUMMARY_MAX_INPUT_CHARS:
        selected: list[dict] = chunks
    else:
        average_chars: float = total_chars / len(chunks)
        count: int = max(2, int(settings.SUMMARY_MAX_INPUT_CHARS // average_chars))
        selected = []
        used_chars: int = 0
        for position in range(count):
            chunk: dict = chunks[round(position * (len(chunks) - 1) / (count - 1))]
            if used_chars + len(chunk["text"]) <= settings.SUMMARY_MAX_INPUT_CHARS:
                selected.append(chunk)
                used_chars += len(chunk["text"])

    return "\n\n".join(chunk["text"] for chunk in selected)


def generate_initial_summary(doc_id: str, title: str, chunks: list[dict]) -> None:
    """
    Belgenin seçkisini küçük modele gönderir; belgenin dilinde dönen özeti ve dilin adını
    documents tablosuna (initial_summary, summary_language) yazar.
    Model hatası (kota, ağ, şema, kesilme) belgeyi bozmaz; yalnızca log'a uyarı yazılır, özet boş kalır.
    """
    messages: list[dict] = [
        {"role": "system", "content": get_document_summary_prompt()},
        {"role": "user", "content": f"DOCUMENT TITLE: {title}\n\nEXCERPTS:\n{select_summary_excerpts(chunks)}"},
    ]
    try:
        summary: DocumentSummary = call_groq(
            messages=messages,
            model=settings.MODEL_ROUTER_QUIZ,
            response_model=DocumentSummary,
            max_completion_tokens=settings.SUMMARY_MAX_COMPLETION_TOKENS,
            temperature=settings.SUMMARY_TEMPERATURE,
        )
        update_initial_summary(doc_id, summary.summary, summary.language)
    except (groq.APIError, ValidationError, LLMOutputTruncatedError, httpx.HTTPError) as error:
        logger.warning(f"Belge özeti üretilemedi (doc_id={doc_id}): {error!r}")


def translate_summaries(summaries: list[str], language: str) -> list[str]:
    """
    Verilen özetleri tek çağrıda küçük modele language diline çevirtir ve aynı sırayla döndürür.
    Model hata verirse ya da çeviri sayısı tutmazsa özetleri çevirmeden döndürür.
    """
    numbered: str = "\n\n".join(f"{index}. {summary}" for index, summary in enumerate(summaries, start=1))
    messages: list[dict] = [
        {"role": "system", "content": get_summary_translation_prompt(language)},
        {"role": "user", "content": f"TEXTS:\n{numbered}"},
    ]
    try:
        result: SummaryTranslation = call_groq(
            messages=messages,
            model=settings.MODEL_ROUTER_QUIZ,
            response_model=SummaryTranslation,
            max_completion_tokens=settings.TRANSLATE_MAX_COMPLETION_TOKENS,
            temperature=settings.TRANSLATE_TEMPERATURE,
        )
    except (groq.APIError, ValidationError, LLMOutputTruncatedError, httpx.HTTPError) as error:
        logger.warning(f"Özet çevrilemedi ({language}): {error!r}")
        return summaries

    if len(result.translations) != len(summaries):
        logger.warning(f"Özet çevirisi sayısı tutmadı: {len(summaries)} gönderildi, {len(result.translations)} döndü")
        return summaries
    return result.translations


def build_overview_response(documents: list[dict], language: str) -> ChatResponse | None:
    """
    Seçili belgelerin hazır ön özetlerinden "summary" durumlu bir ChatResponse kurar. Dili sorunun
    dilinden (language) farklı olan özetler çevrilir; language boşsa çeviri yapılmaz. Birden fazla
    belgede her özet başlığıyla alt alta gelir. Belgelerden biri bile özetsizse None döner
    (router normal aramaya devam eder).
    """
    if any(not document["initial_summary"] for document in documents):
        return None

    summaries: list[str] = [document["initial_summary"] for document in documents]
    foreign: list[int] = [
        index for index, document in enumerate(documents)
        if language and (document["summary_language"] or "").lower() != language.lower()
    ]
    if foreign:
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
