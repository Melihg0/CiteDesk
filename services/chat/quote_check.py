import logging
import unicodedata
from difflib import SequenceMatcher

from core.config import settings
from models.schemas import ChatResponse, ModelAnswer, SourceQuote

logger = logging.getLogger(__name__)

# Tipografik tırnak, kesme ve tire karakterlerinin düz karşılıkları
_TYPOGRAPHY_MAP: dict[int, str] = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'",
    "“": '"', "”": '"', "„": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-",
})


def normalize_text(text: str) -> str:
    """
    Metni karşılaştırmaya hazırlar: Unicode'u sadeleştirir, tipografik tırnak/tireyi düzleştirir,
    tüm boşlukları tek boşluğa indirir ve küçük harfe çevirir. Aynı fonksiyon hem alıntıya
    hem chunk metnine uygulanır.
    """
    text = unicodedata.normalize("NFKC", text).translate(_TYPOGRAPHY_MAP)
    return " ".join(text.split()).lower()


def check_quotes(quotes: list[str], chunks: list[dict], documents: list[dict]) -> list[dict]:
    """
    Modelin verdiği alıntıları retrieval sırasıyla chunk'larda arar. Önce birebir (normalize edilmiş)
    arar; bulamazsa ve alıntı yeterince uzunsa en uzun ortak parça oranına bakar. Bulunan her alıntıya
    chunk'tan doc_id ve sayfa numarasını yazar; tekrar edenleri atar, en fazla QUOTE_MAX_COUNT döndürür.
    """
    documents_by_id: dict[str, dict] = {doc["doc_id"]: doc for doc in documents}
    normalized_chunks: list[str] = [normalize_text(chunk["text"]) for chunk in chunks]
    verified: list[dict] = []
    seen: set[str] = set()

    for quote in quotes:
        quote_normalized: str = normalize_text(quote)
        if len(quote_normalized) < settings.QUOTE_MIN_CHARS or quote_normalized in seen:
            continue

        for chunk, chunk_normalized in zip(chunks, normalized_chunks):
            found: bool = quote_normalized in chunk_normalized
            if not found and len(quote_normalized) >= settings.QUOTE_FUZZY_MIN_CHARS:
                longest_match = SequenceMatcher(
                    None, chunk_normalized, quote_normalized, autojunk=False
                ).find_longest_match(0, len(chunk_normalized), 0, len(quote_normalized))
                found = longest_match.size >= settings.QUOTE_FUZZY_RATIO * len(quote_normalized)

            if found:
                doc_info: dict = documents_by_id.get(chunk["doc_id"], {})
                verified.append({
                    "doc_id": chunk["doc_id"],
                    "source_title": doc_info.get("title", "Bilinmeyen Kaynak"),
                    "source_type": doc_info.get("source_type", "pdf"),
                    "location": chunk["page_number"],
                    "quote": quote,
                    "chunk_text": chunk["text"],
                })
                seen.add(quote_normalized)
                break
        else:
            logger.info(f"Alıntı doğrulanamadı: {quote[:80]!r}")

        if len(verified) == settings.QUOTE_MAX_COUNT:
            break

    logger.info(f"Alıntı: modelin verdiği {len(quotes)}, doğrulanan {len(verified)}")
    return verified


def build_chat_response(
        answer: ModelAnswer,
        chunks: list[dict],
        documents: list[dict],
        not_found_text: str,
) -> ChatResponse:
    """
    Modelin cevabını kullanıcıya dönen ChatResponse'a çevirir. Doğrulanan alıntı varsa "found";
    yoksa "not_found". Alıntı yokken ek açıklama doluysa belge cevabı boş bırakılır (tek gri kutu),
    boşsa not_found_text yazılır.
    """
    verified: list[dict] = check_quotes(answer.evidence, chunks, documents)

    if verified:
        status = "found"
        document_answer = answer.document_answer
    else:
        status = "not_found"
        document_answer = "" if answer.explanation else not_found_text

    return ChatResponse(
        status=status,
        document_answer=document_answer,
        explanation=answer.explanation,
        evidence=[
            SourceQuote(**{field: item[field] for field in SourceQuote.model_fields})
            for item in verified
        ],
    )
