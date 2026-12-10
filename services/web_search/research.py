"""
Web araştırması: arama sonuçlarının ilk sayfalarını güvenli getiriciyle açar ve sayfa başına soruyla en çok
örtüşen parçayı seçer. Çıkan parçalar belge chunk'larıyla aynı biçimdedir (check_quotes ve prompt biçimlendirme
aynı yoldan geçer); ek olarak sayfanın tam metnini taşır, alıntılar o tam metinde doğrulanır.
"""
import logging
import re
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from typing import NamedTuple
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from core.config import settings
from core.deadline import elapsed_seconds, require_time
from core.errors import ExternalServiceError, InvalidInputError, ServiceBusyError, WebSearchError
from services.chat.quote_check import normalize_text
from services.sources.web import WebPage, cut_at_element_limit, extract_page_text
from services.sources.web_fetch import fetch_page, short_url
from services.web_search.providers import SearchResult, is_site_host, search_web

logger = logging.getLogger(__name__)
_STEM_CHARS: int = 5   # Türkçe ekler kelimeyi uzatır: kelimenin ilk 5 harfi eşleşmede yeterli sayılır


class WebResearch(NamedTuple):
    """
    chunks: modele giden sayfa parçaları ({"doc_id", "page_number", "text": en kısa parça, "excerpts": sağlayıcı →
    (parça, bölüm no) (WEB_EXCERPT_CHARS), "full_text": sayfa metni, "timeline"});
    documents: bu parçalar için belge kayıtlarının yerini tutan sözlükler ({"doc_id", "title", "source_type", "url"}).
    """

    chunks: list[dict]
    documents: list[dict]


def research_web(web_query: str, question: str, official_sites: tuple[str, ...] = ()) -> WebResearch:
    """
    web_query'yi arar, sonuçların hepsini paralel açar ve arama sırasına göre okunabilen ilk WEB_PAGES_TO_USE sayfadan
    question ile en çok örtüşen parçayı seçer. official_sites verilirse (Türkçe hukuk sorusu) önce yalnızca o sitelerde
    aranır; okunabilir sayfa çıkmazsa genel arama yapılır ve her sayfa sitesinin resmi listede olup olmadığını "official"
    alanında taşır (resmi olmayan kaynak arayüzde işaretlenir). İsteğe bağlı adımdır: istek 50 sn'yi geçtiyse ya da
    kalan süre arama, sayfalar ve cevap modeli için yetmiyorsa ServiceBusyError; arama başarısızsa ya da hiçbir sayfa
    okunamadıysa WebSearchError.
    """
    if elapsed_seconds() >= settings.CHAT_OPTIONAL_STEP_CUTOFF_SECONDS:
        raise ServiceBusyError("web araması atlandı: istek süresi doldu")
    words: set[str] = question_stems(f"{question} {web_query}")
    opened: list[tuple[SearchResult, str, WebPage]] = []
    if official_sites:
        try:
            opened = _search_and_open(web_query, official_sites, official_sites)
        except WebSearchError as error:
            logger.info(f"Resmi sitelerde arama sonuç vermedi, genel aramaya geçiliyor: {error}")
    if not opened:
        opened = _search_and_open(web_query, (), official_sites)

    chunks: list[dict] = []
    documents: list[dict] = []
    for result, final_url, page in opened:
        doc_id: str = f"web:{len(chunks) + 1}"
        excerpts: dict[str, tuple[str, int]] = {
            provider: pick_excerpt(page.parts, words, max_chars) for provider, max_chars in settings.WEB_EXCERPT_CHARS.items()
        }
        excerpt, section = min(excerpts.values(), key=lambda item: len(item[0]))
        chunks.append({
            "doc_id": doc_id,
            "page_number": section,
            "text": excerpt,
            "excerpts": excerpts,
            "full_text": page.text,
            "timeline": _section_timeline(page.parts),
        })
        documents.append({
            "doc_id": doc_id,
            "title": _clean_title(page.title or result.title or urlsplit(final_url).hostname or ""),
            "source_type": "web",
            "url": final_url,
            **({"official": is_site_host(urlsplit(final_url).hostname or "", official_sites)} if official_sites else {}),
        })
    if not chunks:
        raise WebSearchError("sonuç sayfalarının hiçbiri okunamadı")
    logger.info(f"Web araması: {len(chunks)} sayfa kullanıldı")
    return WebResearch(chunks, documents)


def _search_and_open(
    web_query: str, sites: tuple[str, ...], official_sites: tuple[str, ...]
) -> list[tuple[SearchResult, str, WebPage]]:
    """
    Aramayı (sites verilirse yalnızca o sitelerde) yapar ve sonuç sayfalarını açar. official_sites doluysa (hukuk)
    mevzuat.gov.tr künye adresleri kanun metninin adresine çevrilir ve PDF sonuçları atlanır. Süre yetmezse ServiceBusyError.
    """
    require_time(settings.WEB_SEARCH_TIMEOUT_SECONDS + 2 + settings.WEB_PAGES_WAIT_SECONDS + settings.LLM_TIMEOUT_SECONDS)
    results: list[SearchResult] = search_web(web_query, sites)[:settings.WEB_SEARCH_MAX_RESULTS]
    if official_sites:
        results = [
            result._replace(url=legislation_text_url(result.url)) for result in results if not _is_pdf_url(result.url)
        ]
    require_time(settings.WEB_PAGES_WAIT_SECONDS + settings.LLM_TIMEOUT_SECONDS)
    opened = _open_pages(results)
    logger.info(f"Web araması: {len(results)} sayfa açıldı, {len(opened)} okunabildi")
    return opened


def legislation_text_url(url: str) -> str:
    """
    mevzuat.gov.tr'nin künye sayfası adresini (mevzuat?MevzuatNo=..&MevzuatTur=..&MevzuatTertip=..; yalnızca künye
    içerir) kanunun tam metninin bulunduğu MevzuatFihristDetayIframe adresine çevirir; başka adresler olduğu gibi döner.
    """
    parts = urlsplit(url)
    if not is_site_host(parts.hostname or "", ("mevzuat.gov.tr",)) or parts.path.rstrip("/").lower() != "/mevzuat":
        return url
    params: dict[str, list[str]] = parse_qs(parts.query)
    values: dict[str, str] = {}
    for name in ("MevzuatTur", "MevzuatNo", "MevzuatTertip"):
        value: str = (params.get(name) or [""])[0]
        if not value.isdigit():
            return url
        values[name] = value
    return urlunsplit((parts.scheme, parts.netloc, "/anasayfa/MevzuatFihristDetayIframe", urlencode(values), ""))


def _is_pdf_url(url: str) -> bool:
    """Adres bir PDF dosyasını gösteriyor mu (yol .pdf ile bitiyor ya da mevzuat.gov.tr'nin PDF üreticisi)."""
    path: str = urlsplit(url).path.lower()
    return path.endswith(".pdf") or "/file/generatepdf" in path


def _open_pages(results: list[SearchResult]) -> list[tuple[SearchResult, str, WebPage]]:
    """
    Sonuç sayfalarının hepsini paralel açar; arama sırasına göre okunabilen ilk WEB_PAGES_TO_USE sayfayı
    (sonuç, son adres, sayfa) olarak döndürür. Baştaki sayfaların durumu belli olunca (yeterince okunabilen sayfa
    toplandı ya da hepsi bitti) beklemez; WEB_PAGES_WAIT_SECONDS dolunca bitmeyen sayfa bırakılır (ad çözümü zaman
    aşımı kabul etmez).
    """
    if not results:
        return []
    limit: int = settings.WEB_PAGES_TO_USE
    executor = ThreadPoolExecutor(max_workers=len(results), thread_name_prefix="web-page")
    try:
        futures: list[Future] = [executor.submit(_read_page, result) for result in results]
        wait_until: float = time.monotonic() + settings.WEB_PAGES_WAIT_SECONDS
        while not _leading_pages_settled(futures, limit) and (left := wait_until - time.monotonic()) > 0:
            wait([future for future in futures if not future.done()], timeout=left, return_when=FIRST_COMPLETED)
        return [
            (result, *future.result())
            for result, future in zip(results, futures)
            if future.done() and future.result() is not None
        ][:limit]
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def _leading_pages_settled(futures: list[Future], limit: int) -> bool:
    """Sıradaki sayfalar baştan itibaren bitmiş ve aralarında limit kadar okunabilen sayfa varsa (ya da hepsi bittiyse) True."""
    readable: int = 0
    for future in futures:
        if not future.done():
            return False
        if future.result() is not None:
            readable += 1
            if readable >= limit:
                return True
    return True


def _read_page(result: SearchResult) -> tuple[str, WebPage] | None:
    """
    Tek sonuç sayfasını getirip metnini çıkarır. Sayfa açılamazsa (yanlış tür, engel, ağ hatası, metin yok) None döner:
    isteğe bağlı bir sayfa cevabı bozmaz, diğer sayfalarla devam edilir.
    """
    try:
        fetched = fetch_page(result.url, settings.WEB_PAGE_FETCH_TIMEOUT_SECONDS)
        page: WebPage = extract_page_text(cut_at_element_limit(fetched.html), fetched.final_url, precise=True)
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
    soru kelimelerinin (stems) en çok farklısını içeren pencere kazanır. Eşitlikte sırayla: daha uzun olan
    (WEB_EXCERPT_ENOUGH_CHARS'tan uzun pencereler eşit sayılır), soru kelimesi içeren satırla başlayan, sayfada ilk gelen
    (hiç kelime yoksa sayfanın başı). Tek bir satır max_chars'ı aşarsa kelime sınırında kesilir.
    Pencerenin metnini ve ilk satırının bölüm numarasını döndürür.
    """
    texts: list[str] = [part["text"] for part in parts]
    normalized: list[str] = [_fold(text) for text in texts]
    found: list[set[str]] = [{stem for stem in stems if stem in line} for line in normalized]
    best_score, best_start, best_end = (-1, 0, False), 0, 1
    for start in range(len(texts)):
        end, size, window_hits = start, 0, set()
        while end < len(texts) and (end == start or size + len(texts[end]) + 1 <= max_chars):
            size += len(texts[end]) + 1
            window_hits |= found[end]
            end += 1
        enough_length: int = min(size - 1, max_chars, settings.WEB_EXCERPT_ENOUGH_CHARS) if window_hits else 0
        score: tuple[int, int, bool] = (len(window_hits), enough_length, bool(found[start]))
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
