import logging
import math
import unicodedata
from typing import NamedTuple

from core.config import settings
from core.messages import get_message
from models.schemas import ChatResponse, ModelAnswer, SourceQuote, WebModelAnswer

logger = logging.getLogger(__name__)


class GeneratedAnswer(NamedTuple):
    """
    Bir sohbet cevabının tamamı. verified ve web_verified, kayıtta saklanacak doğrulanmış alıntılardır (chunk_text dahil);
    model cevabı yazan model (hazır özette yok); web_status web aramasının durumudur: "" (kullanılmadı),
    "used" (sonuçlar modele gitti) ya da "unavailable" (arama istendi ama yapılamadı). sent_chunks, cevabı yazan modele
    giden chunk'ların (doc_id, metin) ikilileridir (aynı chunk'larla ikinci istek atmamak için).
    """

    response: ChatResponse
    verified: list[dict]
    web_verified: list[dict]
    model: str | None
    web_status: str
    sent_chunks: frozenset[tuple[str, str]] = frozenset()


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


def get_matched_text(chunk_text: str, start: int, end: int, whole_words: bool) -> str:
    """
    normalize_text(chunk_text) içindeki [start, end) aralığına denk gelen özgün kelimeleri tek boşlukla
    döndürür (büyük harf ve Türkçe karakterler korunur; arayüz PDF'te bunu arar). whole_words True ise
    yalnızca aralığın tamamen içinde kalan kelimeler, değilse aralığa değen bütün kelimeler alınır.
    """
    selected: list[str] = []
    position: int = 0
    for word in chunk_text.split():
        length: int = len(normalize_text(word))
        if not length:
            continue
        word_end: int = position + length
        inside: bool = position >= start and word_end <= end
        touches: bool = position < end and word_end > start
        if inside or (touches and not whole_words):
            selected.append(word)
        position = word_end + 1  # kelimeler arasındaki tek boşluk
    return " ".join(selected)


def locate_timeline_second(normalized_chunk: str, start: int, timeline: list[list[int]], default: int) -> int:
    """
    YouTube ve web chunk'ında eşleşmenin başladığı satırın saniyesini (web'de bölüm no'sunu) bulur. timeline [kelime sırası, saniye]
    çiftleridir (satırın ilk kelimesi); start normalize edilmiş metindeki karakter konumudur. Çizelge
    bozuksa ya da boşsa default (chunk'ın ilk saniyesi) döner.
    """
    word_index: int = normalized_chunk.count(" ", 0, start)
    second: int = default
    for first_word, line_second in timeline:
        if first_word > word_index:
            break
        second = line_second
    return second


def find_fuzzy_match(haystack: str, quote: str) -> tuple[int, int] | None:
    """
    haystack ile alıntının en uzun ortak parçası alıntının en az QUOTE_FUZZY_RATIO'su kadarsa parçanın haystack'teki
    (başlangıç, uzunluk) ikilisini, değilse None döndürür. Bu uzunluktaki (needed) her ortak parça alıntının ortasındaki
    [L - needed, needed) kısmını içerir (oran 0,5'ten büyük olmalı): o kısım birebir aranır, bulunduğu her yerde parça
    iki yana genişletilir. Maliyet metin uzunluğuyla doğrusaldır; tekrarlı metinde en çok QUOTE_FUZZY_MAX_SPOTS yere bakılır.
    """
    length: int = len(quote)
    needed: int = math.ceil(settings.QUOTE_FUZZY_RATIO * length)
    core_start: int = length - needed
    core: str = quote[core_start:needed]
    best: tuple[int, int] | None = None
    position: int = haystack.find(core)
    for _ in range(settings.QUOTE_FUZZY_MAX_SPOTS):
        if position < 0:
            break
        left: int = 0
        while left < core_start and left < position and haystack[position - left - 1] == quote[core_start - left - 1]:
            left += 1
        core_end: int = position + len(core)
        right: int = 0
        while needed + right < length and core_end + right < len(haystack) \
                and haystack[core_end + right] == quote[needed + right]:
            right += 1
        size: int = left + len(core) + right
        if size >= needed and (best is None or size > best[1]):
            best = (position - left, size)
        position = haystack.find(core, position + 1)
    return best


def check_quotes(
    quotes: list[str], chunks: list[dict], documents: list[dict], max_count: int = settings.QUOTE_MAX_COUNT
) -> list[dict]:
    """
    Modelin verdiği alıntıları retrieval sırasıyla chunk'larda arar. Önce birebir (normalize edilmiş)
    arar; bulamazsa ve alıntı yeterince uzunsa en uzun ortak parça oranına bakar. Bulunan her alıntıya
    chunk'tan doc_id, sayfa numarasını ve chunk'ta eşleşen metni (match_text) yazar; tekrar edenleri atar,
    en fazla max_count döndürür. Web sayfası chunk'ı (kaynak bilgisindeki "url" ile) iki metin taşır: "text" modele
    giden parça, "full_text" sayfanın tamamı; birebir arama tam metinde, bulanık eşleşme yalnızca parçada yapılır
    (bulanık eşleşme uzun metinde çok yavaştır). Web sonucunun doc_id'si boş döner, adresi "url" alanına yazılır.
    """
    documents_by_id: dict[str, dict] = {doc["doc_id"]: doc for doc in documents}
    normalized_chunks: list[str] = [normalize_text(chunk["text"]) for chunk in chunks]
    normalized_full: list[str] = [
        normalize_text(chunk["full_text"]) if "full_text" in chunk else normalized
        for chunk, normalized in zip(chunks, normalized_chunks)
    ]
    verified: list[dict] = []
    seen: set[str] = set()

    for quote in quotes:
        quote_normalized: str = normalize_text(quote)
        if len(quote_normalized) < settings.QUOTE_MIN_CHARS or quote_normalized in seen:
            continue

        for chunk, chunk_normalized, full_normalized in zip(chunks, normalized_chunks, normalized_full):
            source_text: str = chunk.get("full_text", chunk["text"])
            haystack: str = full_normalized
            start: int = haystack.find(quote_normalized)
            size: int = len(quote_normalized)
            exact: bool = start >= 0
            found: bool = exact
            if not found and len(quote_normalized) >= settings.QUOTE_FUZZY_MIN_CHARS:
                source_text, haystack = chunk["text"], chunk_normalized
                fuzzy: tuple[int, int] | None = find_fuzzy_match(haystack, quote_normalized)
                found = fuzzy is not None
                if found:
                    start, size = fuzzy

            if found:
                doc_info: dict = documents_by_id.get(chunk["doc_id"], {})
                location: int = chunk["page_number"]
                if doc_info.get("source_type") in ("youtube", "web") and chunk.get("timeline") and haystack is full_normalized:
                    location = locate_timeline_second(haystack, start, chunk["timeline"], location)
                verified.append({
                    "doc_id": "" if doc_info.get("url") else chunk["doc_id"],
                    "source_title": doc_info.get("title", get_message("unknown_source")),
                    "source_type": doc_info.get("source_type", "pdf"),
                    "location": location,
                    "quote": quote,
                    "match_text": get_matched_text(source_text, start, start + size, whole_words=not exact),
                    "url": doc_info.get("url", ""),
                    "unofficial": doc_info.get("official") is False,
                    "chunk_text": chunk["text"],
                })
                seen.add(quote_normalized)
                break
        else:
            logger.info(f"Alıntı doğrulanamadı: {quote[:settings.LOG_QUOTE_MAX_CHARS]!r}")

        if len(verified) == max_count:
            break

    logger.info(f"Alıntı: modelin verdiği {len(quotes)}, doğrulanan {len(verified)}")
    return verified


def build_chat_response(
    answer: ModelAnswer | WebModelAnswer, verified: list[dict], web_verified: list[dict] | None = None
) -> ChatResponse:
    """
    Modelin cevabını ve check_quotes'un doğruladığı alıntıları ChatResponse'a çevirir. Doğrulanan belge alıntısı
    varsa "found"; yoksa "not_found" ve belge cevabı boş (durum yalnızca belge alıntısına bakar). Web cevabı
    yalnızca doğrulanan web alıntısı varsa kalır. Sabit "bulunamadı" metnini add_not_found_text ekler.
    """
    status: str = "found" if verified else "not_found"
    web_verified = web_verified or []
    web_answer: str = answer.web_answer if web_verified and isinstance(answer, WebModelAnswer) else ""

    return ChatResponse(
        status=status,
        document_answer=answer.document_answer if verified else "",
        explanation=answer.explanation,
        evidence=_to_source_quotes(verified),
        web_answer=web_answer,
        web_evidence=_to_source_quotes(web_verified) if web_answer else [],
    )


def _to_source_quotes(verified: list[dict]) -> list[SourceQuote]:
    """check_quotes'un doğruladığı alıntıları kullanıcıya giden biçime çevirir (chunk metni gitmez)."""
    return [SourceQuote(**{field: item[field] for field in SourceQuote.model_fields}) for item in verified]


def add_not_found_text(status: str | None, content: str, explanation: str, language: str) -> str:
    """
    Kullanıcıya dönecek belge cevabı. "not_found" cevapta ne metin ne açıklama varsa language dilindeki
    sabit "bulunamadı" metnini, diğer durumlarda content'i olduğu gibi döndürür. Sabit metin kayda
    yazılmaz; cevap ve geçmiş dönerken eklenir.
    """
    if status == "not_found" and not content and not explanation:
        return get_message("answer_not_found", language)
    return content


def get_web_notice(web_status: str | None, language: str) -> str:
    """Web araması istenip yapılamadıysa ("unavailable") language dilindeki kullanıcı notunu, yoksa boş metin döndürür."""
    return get_message("web_search_unavailable", language) if web_status == "unavailable" else ""
