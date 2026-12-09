"""
Web araştırması: arama sonuçlarının ilk sayfalarını güvenli getiriciyle açar ve sayfa başına soruyla en çok
örtüşen parçayı seçer. Çıkan parçalar belge chunk'larıyla aynı biçimdedir (check_quotes ve prompt biçimlendirme
aynı yoldan geçer); ek olarak sayfanın tam metnini taşır, alıntılar o tam metinde doğrulanır.
"""
import logging
import re
from concurrent.futures import ThreadPoolExecutor, wait
from typing import NamedTuple
from urllib.parse import urlsplit

from core.config import settings
from core.deadline import elapsed_seconds, require_time
from core.errors import ExternalServiceError, InvalidInputError, ServiceBusyError, WebSearchError
from services.chat.quote_check import normalize_text
from services.sources.web import WebPage, extract_page_text
from services.sources.web_fetch import fetch_page, short_url
from services.web_search.providers import SearchResult, search_web

logger = logging.getLogger(__name__)
_STEM_CHARS: int = 5   # Türkçe ekler kelimeyi uzatır: kelimenin ilk 5 harfi eşleşmede yeterli sayılır


class WebResearch(NamedTuple):
    """
    chunks: modele giden sayfa parçaları ({"doc_id", "page_number", "text": parça, "full_text": sayfa metni, "timeline"});
    documents: bu parçalar için belge kayıtlarının yerini tutan sözlükler ({"doc_id", "title", "source_type", "url"}).
    """

    chunks: list[dict]
    documents: list[dict]


def research_web(web_query: str, question: str) -> WebResearch:
    """
    web_query'yi arar, ilk WEB_PAGES_TO_OPEN sonucun sayfasını paralel açar ve her sayfadan question ile en çok
    örtüşen parçayı seçer. İsteğe bağlı adımdır: istek 50 sn'yi geçtiyse ya da kalan süre arama, sayfalar ve cevap
    modeli için yetmiyorsa ServiceBusyError; arama başarısızsa ya da hiçbir sayfa okunamadıysa WebSearchError.
    """
    if elapsed_seconds() >= settings.CHAT_OPTIONAL_STEP_CUTOFF_SECONDS:
        raise ServiceBusyError("web araması atlandı: istek süresi doldu")
    require_time(settings.WEB_SEARCH_TIMEOUT_SECONDS + 2 + settings.WEB_PAGES_WAIT_SECONDS + settings.LLM_TIMEOUT_SECONDS)
    results: list[SearchResult] = search_web(web_query)[:settings.WEB_PAGES_TO_OPEN]

    require_time(settings.WEB_PAGES_WAIT_SECONDS + settings.LLM_TIMEOUT_SECONDS)
    words: set[str] = question_stems(f"{question} {web_query}")
    pages: list[tuple[str, WebPage] | None] = _open_pages(results)

    chunks: list[dict] = []
    documents: list[dict] = []
    for result, opened in zip(results, pages):
        if opened is None:
            continue
        final_url, page = opened
        doc_id: str = f"web:{len(chunks) + 1}"
        excerpt, section = pick_excerpt(page.parts, words, settings.WEB_EXCERPT_CHARS)
        chunks.append({
            "doc_id": doc_id,
            "page_number": section,
            "text": excerpt,
            "full_text": page.text,
            "timeline": _section_timeline(page.parts),
        })
        documents.append({
            "doc_id": doc_id,
            "title": _clean_title(page.title or result.title or urlsplit(final_url).hostname or ""),
            "source_type": "web",
            "url": final_url,
        })
    if not chunks:
        raise WebSearchError("sonuç sayfalarının hiçbiri okunamadı")
    logger.info(f"Web araması: {len(chunks)} sayfa okundu")
    return WebResearch(chunks, documents)


def _open_pages(results: list[SearchResult]) -> list[tuple[str, WebPage] | None]:
    """
    Sonuç sayfalarını paralel açar; sonuçla aynı sırada (final_url, sayfa) ya da açılamayan için None döndürür.
    WEB_PAGES_WAIT_SECONDS içinde bitmeyen sayfa bırakılır (ad çözümü zaman aşımı kabul etmez).
    """
    if not results:
        return []
    executor = ThreadPoolExecutor(max_workers=len(results), thread_name_prefix="web-page")
    try:
        futures = [executor.submit(_read_page, result) for result in results]
        wait(futures, timeout=settings.WEB_PAGES_WAIT_SECONDS)
        return [future.result() if future.done() else None for future in futures]
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def _read_page(result: SearchResult) -> tuple[str, WebPage] | None:
    """
    Tek sonuç sayfasını getirip metnini çıkarır. Sayfa açılamazsa (yanlış tür, engel, ağ hatası, metin yok) None döner:
    isteğe bağlı bir sayfa cevabı bozmaz, diğer sayfalarla devam edilir.
    """
    try:
        fetched = fetch_page(result.url, settings.WEB_PAGE_FETCH_TIMEOUT_SECONDS)
        page: WebPage = extract_page_text(fetched.html, fetched.final_url)
    except (InvalidInputError, ExternalServiceError) as error:
        logger.info(f"Web sayfası atlandı ({short_url(result.url)}): {type(error).__name__} {error.message_key}")
        return None
    except Exception as error:  # noqa: BLE001 - iş parçacığı sınırı; bozuk bir sayfa isteğe bağlı adımı düşürmemeli
        logger.warning(f"Web sayfası işlenemedi ({short_url(result.url)}): {type(error).__name__}")
        return None
    if sum(len(part["text"]) for part in page.parts) < settings.WEB_MIN_TEXT_CHARS:
        logger.info(f"Web sayfası atlandı ({short_url(result.url)}): okunabilir metin yok")
        return None
    return fetched.final_url, page


def _fold(text: str) -> str:
    """Metni karşılaştırma için normalize eder ve büyük İ'nin küçük harfe çevrilirken eklediği birleştirici noktayı atar."""
    return normalize_text(text).replace("\u0307", "")


def question_stems(text: str) -> set[str]:
    """Metindeki uzun kelimelerin (WEB_EXCERPT_MIN_WORD_CHARS ve üstü) ilk _STEM_CHARS harfini döndürür."""
    return {
        word[:_STEM_CHARS]
        for word in re.findall(r"\w+", _fold(text))
        if len(word) >= settings.WEB_EXCERPT_MIN_WORD_CHARS
    }


def pick_excerpt(parts: list[dict], stems: set[str], max_chars: int) -> tuple[str, int]:
    """
    Sayfa satırlarından (parts: bölüm no ve metin) en fazla max_chars karakterlik ardışık satır penceresini seçer:
    soru kelimelerinin (stems) en çok farklısını içeren pencere kazanır, eşitlikte soru kelimesi içeren satırla başlayan, o da eşitse sayfada ilk gelen. Tek bir satır
    max_chars'ı aşarsa kelime sınırında kesilir. Pencerenin metnini ve ilk satırının bölüm numarasını döndürür.
    """
    texts: list[str] = [part["text"] for part in parts]
    normalized: list[str] = [_fold(text) for text in texts]
    found: list[set[str]] = [{stem for stem in stems if stem in line} for line in normalized]
    best_score, best_start, best_end = (-1, False), 0, 1
    for start in range(len(texts)):
        end, size, window_hits = start, 0, set()
        while end < len(texts) and (end == start or size + len(texts[end]) + 1 <= max_chars):
            size += len(texts[end]) + 1
            window_hits |= found[end]
            end += 1
        score: tuple[int, bool] = (len(window_hits), bool(found[start]))
        if score > best_score:
            best_score, best_start, best_end = score, start, end
    excerpt: str = "\n".join(texts[best_start:best_end])
    if len(excerpt) > max_chars:
        excerpt = excerpt[:max_chars].rsplit(" ", 1)[0]
    return excerpt, parts[best_start]["page_number"]


def _section_timeline(parts: list[dict]) -> list[list[int]]:
    """Sayfa tam metni için [kelime sırası, bölüm no] çizelgesi (bölüm değiştikçe bir kayıt); alıntının bölümü bundan bulunur."""
    timeline: list[list[int]] = []
    word_index: int = 0
    for part in parts:
        if not timeline or timeline[-1][1] != part["page_number"]:
            timeline.append([word_index, part["page_number"]])
        word_index += len(part["text"].split())
    return timeline


def _clean_title(title: str) -> str:
    """Sayfa başlığını tek satıra indirir ve TITLE_MAX_CHARS ile sınırlar (başlık modele giden metindir, kullanıcı belgesi değildir)."""
    return " ".join(title.split())[:settings.TITLE_MAX_CHARS]
