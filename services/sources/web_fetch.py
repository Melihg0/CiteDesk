"""
Web sayfasını güvenle getirme: adres kontrolü ve HTML indirme. Sunucunun iç adreslerine (yerel, özel ağ,
bulut meta verisi) hiçbir aşamada bağlanılmaz: adın çözümü ve kontrolü bağlantının kurulduğu anda yapılır ve
bağlantı kontrol edilen IP'ye açılır, böylece kontrolden sonra adın başka bir adrese çözülmesi (DNS rebinding)
ve yönlendirmelerle iç adrese geçilmesi engellenir. Metin çıkarma services/sources/web.py'dedir.
"""
import ipaddress
import logging
import re
import socket
import time
import zlib
from collections.abc import Iterator
from typing import NamedTuple
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpcore
import httpx

from core.config import settings
from core.errors import InvalidInputError, WebFetchError

logger = logging.getLogger(__name__)

HTML_CONTENT_TYPES: tuple[str, ...] = ("text/html", "application/xhtml+xml")
# Kabul edilen sıkıştırma biçimleri (istekte "identity" istense de bazı siteler sıkıştırır). gzip/deflate burada,
# her adımda en fazla WEB_DECODE_BLOCK_BYTES açılarak çözülür (httpx tek ağ parçasını ~1000 kata, ~66 MB'a açıyordu);
# br ve zstd reddedilir
ALLOWED_CONTENT_ENCODINGS: tuple[str, ...] = ("", "identity", "gzip", "deflate")
REDIRECT_STATUSES: tuple[int, ...] = (301, 302, 303, 307, 308)
_BLOCKED_NETWORKS = tuple(ipaddress.ip_network(network) for network in settings.WEB_BLOCKED_NETWORKS)
_IPV6_GLOBAL_UNICAST = ipaddress.ip_network(settings.WEB_IPV6_GLOBAL_UNICAST)
_FORBIDDEN_URL_CHARS = re.compile(r"[\s\x00-\x1f\x7f]")
_NUMERIC_HOST = re.compile(r"[0-9a-fA-FxX.]+")   # inet_aton'un kabul ettiği ondalık/sekizlik/onaltılık yazımlar


class _ShortenHttpxUrl(logging.Filter):
    """httpx her isteği ve yönlendirme adımını tam adresiyle INFO'ya yazar; kullanıcının verdiği adres kısaltılarak gider."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) >= 2:
            record.args = (record.args[0], short_url(str(record.args[1])), *record.args[2:])
        return True


class BlockedAddressError(Exception):
    """Bağlanılmak istenen adres herkese açık değil (iç ağ, yerel, bulut meta verisi)."""


class FetchedPage(NamedTuple):
    """final_url: yönlendirmelerden sonra sayfanın adresi; html: ham bayt (karakter kodunu çıkarıcı bulur)."""

    final_url: str
    html: bytes


def short_url(url: str) -> str:
    """Log'a yazılacak adresi kısaltır (kullanıcı metni)."""
    return url[:settings.LOG_URL_MAX_CHARS]


logging.getLogger("httpx").addFilter(_ShortenHttpxUrl())


def is_public_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """
    Adresin herkese açık internet adresi olup olmadığını söyler. IPv4'ü içinde taşıyan IPv6 yazımları
    (::ffff:a.b.c.d, 6to4, Teredo) içindeki IPv4 ile de kontrol edilir; ayrıca is_global'in genel saydığı
    ama sunucudan erişilebilen aralıklar (Azure sanal ağ servisi, NAT64) ve küresel tek-yayın aralığı dışındaki
    IPv6 adresleri yasaktır.
    """
    candidates: list = [address]
    if isinstance(address, ipaddress.IPv6Address):
        if address not in _IPV6_GLOBAL_UNICAST and address.ipv4_mapped is None:
            return False
        embedded = [address.ipv4_mapped, address.sixtofour, address.teredo[1] if address.teredo else None]
        candidates += [item for item in embedded if item is not None]
    for candidate in candidates:
        if not candidate.is_global or candidate.is_multicast:
            return False
        if any(candidate in network for network in _BLOCKED_NETWORKS if candidate.version == network.version):
            return False
    return True


def _literal_address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Alan adı yerine IP yazılmışsa (127.0.0.1, 2130706433, 0x7f.1, ::1) adresi, değilse None döndürür."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    if _NUMERIC_HOST.fullmatch(host):
        try:
            return ipaddress.IPv4Address(socket.inet_aton(host))
        except OSError:
            return None
    return None


def parse_web_url(url: str) -> str:
    """
    Kullanıcının yazdığı adresi kontrol edip tek biçime getirir (küçük harfli alan adı, varsayılan port ve
    # parçası yok). http/https dışı şema, kullanıcı bilgisi, izinli olmayan port, yerel adlar ve herkese açık
    olmayan IP yazımları reddedilir. Ağa çıkılmaz; alan adlarının çözümü bağlantı anında kontrol edilir.
    """
    text: str = (url or "").strip()
    if not text or len(text) > settings.WEB_MAX_URL_CHARS or _FORBIDDEN_URL_CHARS.search(text):
        raise InvalidInputError("web_url_invalid")
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        port: int | None = parts.port
    except ValueError as error:
        raise InvalidInputError("web_url_invalid") from error
    host: str = (parts.hostname or "").rstrip(".")
    if parts.scheme not in ("http", "https") or not host or len(host) > 253 or parts.username is not None \
            or parts.password is not None or (port is not None and port not in settings.WEB_ALLOWED_PORTS):
        raise InvalidInputError("web_url_invalid")
    if host == "localhost" or host.endswith(settings.WEB_BLOCKED_HOST_SUFFIXES):
        raise InvalidInputError("web_url_blocked")
    literal = _literal_address(host)
    if literal is not None and not is_public_address(literal):
        raise InvalidInputError("web_url_blocked")

    default_port: int = 443 if parts.scheme == "https" else 80
    netloc: str = f"[{host}]" if ":" in host else host
    if port not in (None, default_port):
        netloc += f":{port}"
    return urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))


def resolve_public_addresses(host: str, port: int) -> list[str]:
    """
    Adı çözer ve çıkan HER adresin herkese açık olmasını ister; biri bile iç ağdaysa BlockedAddressError.
    Bağlanılacak adresleri (IPv4 önce) döndürür. Çözüm yapılamazsa httpcore.ConnectError.
    """
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as error:
        raise httpcore.ConnectError(f"ad çözülemedi: {type(error).__name__}") from error
    addresses: list[str] = list(dict.fromkeys(info[4][0].split("%")[0] for info in infos))
    if not addresses:
        raise httpcore.ConnectError("ad çözülemedi: adres yok")
    for address in addresses:
        if not is_public_address(ipaddress.ip_address(address)):
            raise BlockedAddressError(address)
    return sorted(addresses, key=lambda address: ":" in address)


def _clamp_timeout(timeout: float | None, deadline: float, error_class: type[Exception]) -> float:
    """
    Tek ağ işleminin süresini toplam süreden kalanla sınırlar; kalmadıysa error_class (httpcore zaman aşımı) fırlatır.
    Okuma sınırı her çağrıda yeniden hesaplanır: başlığı ya da gövdeyi damla damla gönderen sunucu toplam süreyi aşamaz.
    """
    left: float = deadline - time.monotonic()
    if left <= settings.WEB_DEADLINE_MARGIN_SECONDS:
        raise error_class("toplam süre doldu")
    return left if timeout is None else min(timeout, left)


class _DeadlineStream(httpcore.NetworkStream):
    """Ağ akışı sarmalayıcısı: okuma, yazma ve TLS el sıkışması fetch_page'in toplam süresini aşamaz."""

    def __init__(self, stream: httpcore.NetworkStream, deadline: float) -> None:
        self._stream = stream
        self._deadline = deadline

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._stream.read(max_bytes, _clamp_timeout(timeout, self._deadline, httpcore.ReadTimeout))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._stream.write(buffer, _clamp_timeout(timeout, self._deadline, httpcore.WriteTimeout))

    def close(self) -> None:
        self._stream.close()

    def start_tls(self, ssl_context, server_hostname=None, timeout=None) -> httpcore.NetworkStream:
        # Python'un TLS el sıkışması verilen süreyi bütün el sıkışmasına uygular (tek okuma başına değil)
        clamped: float = _clamp_timeout(timeout, self._deadline, httpcore.ConnectTimeout)
        return _DeadlineStream(self._stream.start_tls(ssl_context, server_hostname, clamped), self._deadline)

    def get_extra_info(self, info: str):
        return self._stream.get_extra_info(info)


class _PinnedBackend(httpcore.SyncBackend):
    """
    Adı kendisi çözüp kontrol eder ve soketi kontrol edilen IP'ye açar (httpcore adı yeniden çözmez). Bağlantı ve
    sonraki her ağ işlemi deadline'a (time.monotonic) kadar sürebilir. Ad çözümü (getaddrinfo) sistemin süresiyle sınırlıdır.
    """

    def __init__(self, deadline: float) -> None:
        self._deadline = deadline

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        last_error: Exception | None = None
        for address in resolve_public_addresses(host, port)[:2]:
            try:
                stream = super().connect_tcp(
                    address, port, timeout=_clamp_timeout(timeout, self._deadline, httpcore.ConnectTimeout),
                    local_address=local_address, socket_options=socket_options,
                )
                return _DeadlineStream(stream, self._deadline)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as error:
                last_error = error
        raise last_error

    def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise BlockedAddressError("unix soketi")


class _PinnedTransport(httpx.HTTPTransport):
    """httpx taşıyıcısı; bağlantı havuzu adresi kendi çözen _PinnedBackend ile kurulur (httpx bunu dışarı açmaz)."""

    def __init__(self, deadline: float) -> None:
        super().__init__(trust_env=False)
        self._pool.close()
        self._pool = httpcore.ConnectionPool(
            ssl_context=httpx.create_ssl_context(trust_env=False),
            max_connections=4,
            http1=True,
            http2=False,
            network_backend=_PinnedBackend(deadline),
        )


def _seconds_left(deadline: float) -> float:
    """Toplam süreden kalan saniye; kalmadıysa WebFetchError."""
    left: float = deadline - time.monotonic()
    if left <= 0.1:
        raise WebFetchError("süre doldu")
    return left


def _decoded_blocks(response: httpx.Response, encoding: str) -> Iterator[bytes]:
    """
    Gövdeyi ham okuyup sıkıştırmasını açarak parça parça verir; tek adımda en fazla WEB_DECODE_BLOCK_BYTES açılır.
    deflate önce zlib başlıklı, olmazsa başlıksız denenir (httpx gibi). Bozuk sıkıştırmada WebFetchError.
    """
    if encoding in ("", "identity"):
        yield from response.iter_raw()
        return
    decoder = zlib.decompressobj(32 + zlib.MAX_WBITS if encoding == "gzip" else zlib.MAX_WBITS)
    first_attempt: bool = encoding == "deflate"
    for raw in response.iter_raw():
        data: bytes = raw
        while data:
            try:
                block: bytes = decoder.decompress(data, settings.WEB_DECODE_BLOCK_BYTES)
            except zlib.error as error:
                if not first_attempt:
                    raise WebFetchError("bozuk sıkıştırma") from error
                decoder = zlib.decompressobj(-zlib.MAX_WBITS)
                first_attempt = False
                continue
            first_attempt = False
            yield block
            data = decoder.unconsumed_tail
    try:
        yield decoder.flush()
    except zlib.error as error:
        raise WebFetchError("bozuk sıkıştırma") from error


def _read_html(response: httpx.Response, deadline: float) -> bytes:
    """
    Cevabın gövdesini okur: sıkıştırma biçimi ya da içerik türü uygun değilse okumadan reddeder, açılmış bayt sayısını sayar (başlıktaki
    uzunluğa güvenilmez) ve toplam süreyi her gelen parçada kontrol eder.
    """
    encoding: str = response.headers.get("content-encoding", "").strip().lower()
    if encoding not in ALLOWED_CONTENT_ENCODINGS:
        raise InvalidInputError("web_not_html")
    kind: str = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind == "application/pdf":
        raise InvalidInputError("web_is_pdf")
    if kind and kind not in HTML_CONTENT_TYPES:
        raise InvalidInputError("web_not_html")
    limit_mb: int = settings.WEB_MAX_BYTES // (1024 * 1024)
    declared: str = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > settings.WEB_MAX_BYTES:
        raise InvalidInputError("web_too_large", limit=limit_mb)

    body = bytearray()
    for block in _decoded_blocks(response, encoding):
        if time.monotonic() > deadline:
            raise WebFetchError("süre doldu")
        body += block
        if len(body) > settings.WEB_MAX_BYTES:
            raise InvalidInputError("web_too_large", limit=limit_mb)
        if len(body) == len(block) and body.startswith(b"%PDF-"):
            raise InvalidInputError("web_is_pdf")
    if not kind and b"<html" not in body[:2048].lower() and b"<!doctype html" not in body[:2048].lower():
        raise InvalidInputError("web_not_html")
    return bytes(body)


class _Outcome(NamedTuple):
    status: int
    location: str | None
    body: bytes | None


def _request_once(client: httpx.Client, url: str, deadline: float) -> _Outcome:
    """Tek GET isteği. Yönlendirme ve hata cevaplarının gövdesi okunmaz; başarılı cevabın HTML gövdesi okunur."""
    left: float = _seconds_left(deadline)
    timeout = httpx.Timeout(left, read=min(left, settings.WEB_READ_TIMEOUT_SECONDS))
    try:
        with client.stream("GET", url, timeout=timeout) as response:
            status: int = response.status_code
            if status in REDIRECT_STATUSES:
                return _Outcome(status, response.headers.get("location"), None)
            if status >= 400:
                return _Outcome(status, None, None)
            return _Outcome(status, None, _read_html(response, deadline))
    except BlockedAddressError as error:
        raise InvalidInputError("web_url_blocked") from error
    except (httpx.InvalidURL, httpx.UnsupportedProtocol) as error:
        raise InvalidInputError("web_url_invalid") from error
    except httpx.RequestError as error:
        raise WebFetchError(f"{type(error).__name__} ({short_url(url)})") from error


def _status_error(status: int) -> WebFetchError:
    """Başarısız HTTP durum kodunu kullanıcıya gidecek hataya çevirir."""
    if status in (401, 403, 429):
        return WebFetchError(f"HTTP {status}", message_key="web_blocked_by_site")
    return WebFetchError(f"HTTP {status}", message_key="web_http_error", status=status)


def fetch_page(url: str, timeout_seconds: float | None = None) -> FetchedPage:
    """
    Sayfanın HTML'ini getirir. timeout_seconds yönlendirmeler ve tekrar dahil toplam süredir (verilmezse config).
    Yönlendirmeler elle izlenir (en fazla WEB_MAX_REDIRECTS), her adımda adres yeniden kontrol edilir ve her
    bağlantı kontrol edilen IP'ye açılır. 429/5xx'te süre yetiyorsa bir kez tekrar denenir; bot engeli aşılmaz.
    Adres/içerik sorunlarında InvalidInputError, ağ ve site sorunlarında WebFetchError fırlatır.
    """
    deadline: float = time.monotonic() + (timeout_seconds or settings.WEB_FETCH_TIMEOUT_SECONDS)
    current: str = parse_web_url(url)
    retried: bool = False
    redirects: int = 0
    headers = {"User-Agent": settings.WEB_USER_AGENT, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
               "Accept-Encoding": "identity"}
    with httpx.Client(transport=_PinnedTransport(deadline), follow_redirects=False, trust_env=False, headers=headers) as client:
        while True:
            outcome: _Outcome = _request_once(client, current, deadline)
            if outcome.status in settings.WEB_RETRY_STATUSES and not retried:
                retried = True
                if deadline - time.monotonic() > settings.WEB_RETRY_WAIT_SECONDS + 2:
                    time.sleep(settings.WEB_RETRY_WAIT_SECONDS)
                    continue
            if outcome.status in REDIRECT_STATUSES:
                if not outcome.location:
                    raise WebFetchError(f"HTTP {outcome.status} yönlendirmesinde adres yok", message_key="web_http_error",
                                        status=outcome.status)
                redirects += 1
                if redirects > settings.WEB_MAX_REDIRECTS:
                    raise InvalidInputError("web_too_many_redirects")
                current = parse_web_url(urljoin(current, outcome.location))
                continue
            if outcome.status >= 400:
                raise _status_error(outcome.status)
            return FetchedPage(current, outcome.body or b"")
