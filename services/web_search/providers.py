"""
Web arama sağlayıcıları: ddgs birincil, TAVILY_API_KEY varsa Tavily yedek. Kütüphane hataları adaptörde
WebSearchError'a çevrilir. Sağlayıcı çağrıları ayrı iş parçacığında ve süre sınırıyla yapılır; kütüphane
takılırsa istek beklemez. Kredi sayacı tutulmaz.
"""
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from typing import NamedTuple
from urllib.parse import urlsplit

import requests
import tavily.errors
from ddgs import DDGS
from ddgs.exceptions import DDGSException
from tavily import TavilyClient

from core.config import settings
from core.errors import WebSearchError
from services.sources.youtube import is_youtube_host

logger = logging.getLogger(__name__)
# ddgs motor hatalarını INFO'da, sorgu ve adres içeren metinle yazar; log'a kullanıcı metni gitmesin
logging.getLogger("ddgs").setLevel(logging.WARNING)

_TAVILY_ERRORS: tuple[type[Exception], ...] = (
    tavily.errors.BadRequestError, tavily.errors.ForbiddenError, tavily.errors.InvalidAPIKeyError,
    tavily.errors.MissingAPIKeyError, tavily.errors.TimeoutError, tavily.errors.UsageLimitExceededError,
    requests.RequestException, ValueError,
)


class SearchResult(NamedTuple):
    """Arama sonucu: sayfa adresi, başlık ve sağlayıcının kısa özeti (özet modele gitmez, alıntılar sayfa metninde doğrulanır)."""

    url: str
    title: str
    snippet: str


def search_web(query: str, sites: tuple[str, ...] = ()) -> list[SearchResult]:
    """
    Sorguyu önce ddgs'te arar; hata ya da boş sonuçta ve TAVILY_API_KEY varsa Tavily'de. Yinelenen adresleri,
    http(s) olmayanları ve YouTube adreslerini (sayfa metni yok) atar. sites verilirse arama yalnızca o sitelerde
    yapılır (ddgs'te "site:" ile, Tavily'de include_domains ile) ve başka sitelerden gelen sonuçlar atılır.
    İki sağlayıcı da sonuç vermezse WebSearchError.
    """
    providers: list[tuple[str, Callable[[str, tuple[str, ...]], list[SearchResult]]]] = [("ddgs", _search_ddgs)]
    if settings.TAVILY_API_KEY:
        providers.append(("Tavily", _search_tavily))

    last_error: WebSearchError | None = None
    for name, provider in providers:
        try:
            results: list[SearchResult] = _clean_results(_run_with_timeout(provider, query, sites), sites)
        except WebSearchError as error:
            last_error = error
            logger.warning(f"Web araması: {name} başarısız: {error}")
            continue
        if results:
            logger.info(f"Web araması: {name} {len(results)} sonuç verdi ({query[:settings.LOG_QUESTION_MAX_CHARS]!r})")
            return results
        logger.info(f"Web araması: {name} sonuç vermedi")
    raise last_error or WebSearchError("sağlayıcılar sonuç vermedi")


def _run_with_timeout(
    provider: Callable[[str, tuple[str, ...]], list[SearchResult]], query: str, sites: tuple[str, ...]
) -> list[SearchResult]:
    """Sağlayıcı fonksiyonunu ayrı iş parçacığında, süre sınırıyla çalıştırır; süre dolarsa iş parçacığı bırakılır."""
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="web-search")
    try:
        return executor.submit(provider, query, sites).result(timeout=settings.WEB_SEARCH_TIMEOUT_SECONDS + 2)
    except FutureTimeoutError:
        raise WebSearchError("arama süre sınırını aştı") from None
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def _search_ddgs(query: str, sites: tuple[str, ...]) -> list[SearchResult]:
    """
    ddgs ile metin araması yapar; sites verilirse sorgunun önüne "site:a OR site:b" eklenir. ddgs aralıklı olarak
    "sonuç yok" hatası verdiği için hata alınırsa WEB_SEARCH_DDGS_ATTEMPTS kez denenir; hepsi başarısızsa WebSearchError olur.
    """
    if sites:
        query = " OR ".join(f"site:{site}" for site in sites) + f" {query}"
    for attempt in range(settings.WEB_SEARCH_DDGS_ATTEMPTS):
        try:
            items: list[dict] = DDGS(timeout=settings.WEB_SEARCH_TIMEOUT_SECONDS).text(
                query,
                region=settings.WEB_SEARCH_REGION,
                max_results=settings.WEB_SEARCH_MAX_RESULTS,
                backend=settings.WEB_SEARCH_BACKEND,
            )
        except DDGSException as error:
            if attempt == settings.WEB_SEARCH_DDGS_ATTEMPTS - 1:
                raise WebSearchError(f"ddgs: {type(error).__name__}") from error
            continue
        return [SearchResult(item.get("href") or "", item.get("title") or "", item.get("body") or "") for item in items]
    raise WebSearchError("ddgs: deneme sayısı sıfır")


def _search_tavily(query: str, sites: tuple[str, ...]) -> list[SearchResult]:
    """Tavily ile temel (1 kredi) arama yapar; sites verilirse include_domains ile. Kütüphane hatası WebSearchError olur."""
    try:
        reply: dict = TavilyClient(api_key=settings.TAVILY_API_KEY).search(
            query,
            search_depth="basic",
            max_results=settings.WEB_SEARCH_MAX_RESULTS,
            timeout=settings.WEB_SEARCH_TIMEOUT_SECONDS,
            **({"include_domains": list(sites)} if sites else {}),
        )
    except _TAVILY_ERRORS as error:
        raise WebSearchError(f"Tavily: {type(error).__name__}") from error
    return [
        SearchResult(item.get("url") or "", item.get("title") or "", item.get("content") or "")
        for item in reply.get("results", [])
    ]


def is_site_host(host: str, sites: tuple[str, ...]) -> bool:
    """Adresin sunucu adı sites'tan biri ya da onun alt alanı mı (ör. www.mevzuat.gov.tr -> mevzuat.gov.tr)."""
    host = host.lower().rstrip(".")
    return any(host == site or host.endswith(f".{site}") for site in sites)


def _clean_results(results: list[SearchResult], sites: tuple[str, ...] = ()) -> list[SearchResult]:
    """
    http(s) olmayan, YouTube'a giden ve yinelenen adresleri atar; sites verilirse o sitelerin dışındakileri de atar.
    Sırayı korur.
    """
    cleaned: list[SearchResult] = []
    seen: set[str] = set()
    for result in results:
        parts = urlsplit(result.url)
        if parts.scheme not in ("http", "https") or is_youtube_host(parts.hostname or ""):
            continue
        if sites and not is_site_host(parts.hostname or "", sites):
            continue
        key: str = result.url.split("#")[0]
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(result)
    return cleaned
