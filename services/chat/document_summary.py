import logging

import groq
import httpx
from pydantic import ValidationError

from agents.prompts import get_document_summary_prompt
from core.config import settings
from db.sqlite_db import update_initial_summary
from models.schemas import ChatResponse, DocumentSummary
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
    Belgenin seçkisini küçük modele gönderir ve dönen Türkçe özeti documents.initial_summary'ye yazar.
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
        update_initial_summary(doc_id, summary.summary)
    except (groq.APIError, ValidationError, LLMOutputTruncatedError, httpx.HTTPError) as error:
        logger.warning(f"Belge özeti üretilemedi (doc_id={doc_id}): {error!r}")


def build_overview_response(documents: list[dict]) -> ChatResponse | None:
    """
    Seçili belgelerin hazır ön özetlerinden "summary" durumlu bir ChatResponse kurar. Birden fazla
    belgede her özet başlığıyla alt alta gelir. Belgelerden biri bile özetsizse None döner
    (router normal aramaya devam eder).
    """
    if any(not document["initial_summary"] for document in documents):
        return None

    if len(documents) == 1:
        answer: str = documents[0]["initial_summary"]
    else:
        answer = "\n\n".join(f"**{document['title']}**\n{document['initial_summary']}" for document in documents)

    return ChatResponse(status="summary", document_answer=answer, explanation="", evidence=[])
