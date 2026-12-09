"""
"Daha basit anlat": sohbetin son cevabını arama ve yeni alıntı olmadan sade dille yeniden anlatır. Kanıt kartları
önceki cevaptan kopyalanır; durum ("found" ya da "summary") aynı kalır. Önceki cevapta web cevabı varsa o da
kanıtlarıyla birlikte olduğu gibi kopyalanır (yalnızca belge cevabı sadeleştirilir).
"""
import logging

from agents.prompts import format_simplify_request, get_simplify_prompt
from core.config import settings
from models.schemas import ChatResponse, SimplifiedAnswer, SourceQuote
from services.llm.budget import count_prompt_tokens
from services.chat.quote_check import GeneratedAnswer
from services.llm.chain import call_llm

logger = logging.getLogger(__name__)

# Sadeleştirilebilen cevap durumları; "not_found" cevapta belgeden gelen bir anlatım yoktur
_SIMPLIFIABLE_STATUSES: tuple[str, ...] = ("found", "summary")


def find_simplifiable(messages: list[dict]) -> tuple[str, dict] | None:
    """
    Sohbetin son mesajlarında (eskiden yeniye) en son soru-cevabı bulur. Son mesaj sadeleştirilebilen bir
    asistan cevabıysa (soru metni, cevap mesajı) ikilisini, değilse None döndürür.
    """
    if len(messages) < 2 or messages[-1]["role"] != "assistant":
        return None
    if messages[-1]["references"].get("status") not in _SIMPLIFIABLE_STATUSES:
        return None
    return messages[-2]["content"], messages[-1]


def build_simplify_messages(question: str, answer: dict, passages: list[str], language: str) -> list[dict]:
    """
    Sadeleştirme isteğini kurar (cevap language dilinde; boşsa önceki cevabın dilinde).
    SIMPLIFY_MAX_INPUT_TOKENS aşılırsa kanıt parçaları sondan atılır; soru ve önceki cevap olduğu gibi kalır.
    """
    while True:
        messages: list[dict] = [
            {"role": "system", "content": get_simplify_prompt(language)},
            {"role": "user", "content": format_simplify_request(
                question, answer["content"], answer["references"].get("explanation", ""), passages
            )},
        ]
        if count_prompt_tokens(messages) <= settings.SIMPLIFY_MAX_INPUT_TOKENS:
            return messages
        if not passages:
            logger.warning("Sadeleştirme isteği bütçeden büyük, yine de gönderiliyor")
            return messages
        passages = passages[:-1]


def simplify_answer(question: str, answer: dict, doc_ids: list[str], language: str) -> GeneratedAnswer:
    """
    find_simplifiable'ın bulduğu cevabı cevap zincirine language dilinde yeniden anlattırır. Modele yalnızca
    seçili belgelerin (doc_ids) kanıt parçaları gider: silinen ya da seçimden çıkarılan belgenin metni yeniden gönderilmez.
    Cevabı, kopyalanan kanıt kayıtlarını (chunk_text dahil; web kanıtları da), cevabı yazan modeli ve önceki cevabın
    web durumunu döndürür.
    """
    references: dict = answer["references"]
    evidence: list[dict] = references.get("evidence", [])
    web_evidence: list[dict] = references.get("web_evidence", [])
    passages: list[str] = list(dict.fromkeys(item["chunk_text"] for item in evidence if item["doc_id"] in doc_ids))
    result, model = call_llm(
        "answer",
        build_simplify_messages(question, answer, passages, language),
        SimplifiedAnswer,
        max_completion_tokens=settings.SIMPLIFY_MAX_COMPLETION_TOKENS,
        temperature=settings.SIMPLIFY_TEMPERATURE,
    )
    response = ChatResponse(
        status=references["status"],
        document_answer=result.document_answer,
        explanation=result.explanation,
        evidence=[SourceQuote.model_validate(item) for item in evidence],
        web_answer=references.get("web_answer", ""),
        web_evidence=[SourceQuote.model_validate(item) for item in web_evidence],
    )
    return GeneratedAnswer(response, evidence, web_evidence, model, references.get("web_status", ""))
