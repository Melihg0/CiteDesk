"""
Oturum ve IP başına yükleme, soru ve reddedilen yükleme sınırları: kayan pencere sayaçları. Bellekte tutulur
(tek worker), sunucu yeniden başlayınca sıfırlanır. Belge ya da sohbet silmek hakkı geri vermez.
"""
import ipaddress
import math
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from typing import NamedTuple

from core.config import settings
from core.errors import CostlyInputError, FileTooLargeError, InvalidInputError, TooManyRequestsError

UPLOAD: str = "upload"
QUESTION: str = "question"
REJECTED_UPLOAD: str = "rejected_upload"  # dosyası ya da adresi reddedilen yükleme (hak geri verilse de sayılır)


class UploadTicket(NamedTuple):
    """Ayrılan yükleme hakkının kaydı: arka planda işlenemeyen belgenin hakkı bununla geri verilir."""

    session_id: str
    client_ip: str
    stamp: float


# (işlem, anahtar) -> penceredeki kullanım zamanları, eskiden yeniye
_events: dict[tuple[str, str], deque[float]] = {}
_lock = threading.Lock()
_last_sweep: float = 0.0


def normalize_ip(host: str | None) -> str:
    """
    İstemci adresini sayaç anahtarına çevirir: IPv6 ön ekine göre gruplanır, IPv4'e eşlenmiş IPv6
    IPv4 sayılır, IP olmayan değer olduğu gibi kalır.
    """
    if not host:
        return "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if address.version == 4:
        return str(address)
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(ipaddress.IPv6Network((int(address), settings.LIMIT_IPV6_PREFIX), strict=False))


@contextmanager
def reserve_upload(session_id: str, client_ip: str) -> Iterator[UploadTicket | None]:
    """
    Bir yükleme hakkı ayırır ve kaydını (sınırlar kapalıysa None) verir; hak ya da reddedilen yükleme payı bitmişse
    TooManyRequestsError. Blok hata verirse (yükleme kabul edilmezse) hak geri bırakılır; CostlyInputError'da bırakılmaz.
    Girdisi reddedilen yükleme (InvalidInputError, FileTooLargeError) ayrıca reddedilen yükleme sayacına yazılır.
    Kabul edilip arka planda işlenemeyen yüklemenin hakkı refund_failed_upload ile geri verilir.
    """
    if not settings.LIMITS_ENABLED:
        yield None
        return
    stamp: float = _consume(UPLOAD, session_id, client_ip, also_check=REJECTED_UPLOAD)
    try:
        yield UploadTicket(session_id, client_ip, stamp)
    except (InvalidInputError, FileTooLargeError) as error:
        _record_rejection(session_id, client_ip)
        if not isinstance(error, CostlyInputError):  # kontrolü pahalıya mal olan dosya hakkı harcar
            _release(UPLOAD, session_id, client_ip, stamp)
        raise
    except BaseException:
        _release(UPLOAD, session_id, client_ip, stamp)
        raise


def refund_failed_upload(ticket: UploadTicket | None) -> None:
    """
    Arka planda işlenemeyen yüklemenin hakkını geri verir ve reddedilen yükleme sayacına yazar (işin maliyeti oldu; ret sınırı
    bunu da sayar). Hak zaten geri verildiyse ya da süresi geçtiyse yalnızca ret yazılır. Sınırlar kapalıyken (None) bir şey yapmaz.
    """
    if ticket is None:
        return
    _release(UPLOAD, ticket.session_id, ticket.client_ip, ticket.stamp)
    _record_rejection(ticket.session_id, ticket.client_ip)


def ensure_upload_room(session_id: str, client_ip: str) -> None:
    """
    Yükleme hakkı ya da reddedilen yükleme payı bitmişse TooManyRequestsError; hiçbir şey ayırmaz. Yükleme gövdesi
    okunmadan önce çağrılır (asıl ayırma reserve_upload'da).
    """
    if not settings.LIMITS_ENABLED:
        return
    with _lock:
        now: float = _now()
        _ensure_room(REJECTED_UPLOAD, _keys(REJECTED_UPLOAD, session_id, client_ip), now)
        _ensure_room(UPLOAD, _keys(UPLOAD, session_id, client_ip), now)


def count_question(session_id: str, client_ip: str) -> None:
    """Bir soru hakkı harcar; hak yoksa TooManyRequestsError. Sonraki hatalarda hak geri verilmez."""
    if settings.LIMITS_ENABLED:
        _consume(QUESTION, session_id, client_ip)


def get_usage(session_id: str, client_ip: str) -> dict:
    """
    Kalan yükleme ve soru haklarını döndürür. reset_in_seconds, kalan hakkın bir artacağı ana kadar
    geçecek süredir; hiç kullanım yoksa None.
    """
    with _lock:
        now: float = _now()
        usage: dict = {
            "limits_enabled": settings.LIMITS_ENABLED,
            "window_hours": settings.LIMIT_WINDOW_SECONDS // 3600,
        }
        for name, action in (("uploads", UPLOAD), ("questions", QUESTION)):
            limit: int = _limit_of(action)
            windows: list[deque[float]] = [_active(key, now) for key in _keys(action, session_id, client_ip)]
            remaining: int = max(0, limit - max(len(window) for window in windows))
            # Oturum ve IP'den hangisi daha doluysa hak onun en eski kaydı düşünce artar
            waits: list[float] = [
                window[0] + settings.LIMIT_WINDOW_SECONDS - now
                for window in windows
                if window and limit - len(window) <= remaining
            ]
            usage[name] = {
                "limit": limit,
                "remaining": remaining,
                "reset_in_seconds": math.ceil(max(waits)) if waits else None,
            }
        return usage


def _now() -> float:
    return time.monotonic()


def _limit_of(action: str) -> int:
    return {
        UPLOAD: settings.LIMIT_UPLOADS,
        QUESTION: settings.LIMIT_QUESTIONS,
        REJECTED_UPLOAD: settings.LIMIT_REJECTED_UPLOADS,
    }[action]


def _keys(action: str, session_id: str, client_ip: str) -> list[tuple[str, str]]:
    return [(action, f"session:{session_id}"), (action, f"ip:{client_ip}")]


def _active(key: tuple[str, str], now: float) -> deque[float]:
    """Anahtarın penceredeki kayıtlarını döndürür; süresi geçenleri atar. Kilit altında çağrılır."""
    window: deque[float] = _events.get(key, deque())
    while window and window[0] <= now - settings.LIMIT_WINDOW_SECONDS:
        window.popleft()
    if not window:
        _events.pop(key, None)
    return window


def _consume(action: str, session_id: str, client_ip: str, also_check: str | None = None) -> float:
    """
    Oturum ve IP sayacında yer varsa ikisine de bir kayıt ekler ve zamanını döndürür; biri doluysa
    hiçbirine eklemeden TooManyRequestsError fırlatır. also_check verilirse o sayacın da dolu olmaması gerekir
    (ona kayıt eklenmez).
    """
    keys: list[tuple[str, str]] = _keys(action, session_id, client_ip)
    with _lock:
        now: float = _now()
        if also_check:
            _ensure_room(also_check, _keys(also_check, session_id, client_ip), now)
        _ensure_room(action, keys, now)
        _append(keys, now)
        return now


def _ensure_room(action: str, keys: list[tuple[str, str]], now: float) -> None:
    """Anahtarlardan biri sınıra ulaştıysa işlemin mesajıyla TooManyRequestsError fırlatır. Kilit altında çağrılır."""
    limit: int = _limit_of(action)
    waits: list[float] = [
        (window[0] if window else now) + settings.LIMIT_WINDOW_SECONDS - now
        for window in (_active(key, now) for key in keys)
        if len(window) >= limit
    ]
    if waits:
        hours: int = max(1, math.ceil(max(waits) / 3600))
        if action == UPLOAD:
            raise TooManyRequestsError("limit_uploads", limit=limit, hours=hours)
        if action == REJECTED_UPLOAD:
            raise TooManyRequestsError("limit_rejected_uploads", limit=limit, hours=hours)
        raise TooManyRequestsError("limit_questions", limit=limit, hours=hours)


def _record_rejection(session_id: str, client_ip: str) -> None:
    """Reddedilen yüklemeyi oturum ve IP sayacına sınıra bakmadan yazar."""
    with _lock:
        _append(_keys(REJECTED_UPLOAD, session_id, client_ip), _now())


def _append(keys: list[tuple[str, str]], now: float) -> None:
    """
    Anahtarlara kayıt ekler; son süpürmeden bu yana aralık geçtiyse önce bütün anahtarların süresi geçen kayıtlarını atar
    (bir daha istek göndermeyen istemcinin anahtarı bellekte kalmasın). Kilit altında çağrılır.
    """
    global _last_sweep
    if now - _last_sweep >= settings.LIMIT_SWEEP_INTERVAL_SECONDS:
        for key in list(_events):
            _active(key, now)
        _last_sweep = now
    for key in keys:
        _events.setdefault(key, deque()).append(now)


def _release(action: str, session_id: str, client_ip: str, stamp: float) -> None:
    """_consume'un eklediği kaydı geri alır."""
    with _lock:
        for key in _keys(action, session_id, client_ip):
            if stamp in _events.get(key, ()):
                _events[key].remove(stamp)
