"""
Oturum ve IP başına yükleme ve soru sınırları: kayan pencere sayaçları. Bellekte tutulur (tek worker),
sunucu yeniden başlayınca sıfırlanır. Belge ya da sohbet silmek hakkı geri vermez.
"""
import ipaddress
import math
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager

from core.config import settings
from core.errors import CostlyInputError, TooManyRequestsError

UPLOAD: str = "upload"
QUESTION: str = "question"

# (işlem, anahtar) -> penceredeki kullanım zamanları, eskiden yeniye
_events: dict[tuple[str, str], deque[float]] = {}
_lock = threading.Lock()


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
def reserve_upload(session_id: str, client_ip: str) -> Iterator[None]:
    """
    Bir yükleme hakkı ayırır; hak yoksa TooManyRequestsError. Blok hata verirse (yükleme kabul
    edilmezse) hak geri bırakılır; CostlyInputError'da bırakılmaz.
    """
    if not settings.LIMITS_ENABLED:
        yield
        return
    stamp: float = _consume(UPLOAD, session_id, client_ip)
    try:
        yield
    except CostlyInputError:
        raise  # kontrolü sunucuya pahalıya mal olan dosya hakkı harcar
    except BaseException:
        _release(UPLOAD, session_id, client_ip, stamp)
        raise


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
    return settings.LIMIT_UPLOADS if action == UPLOAD else settings.LIMIT_QUESTIONS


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


def _consume(action: str, session_id: str, client_ip: str) -> float:
    """
    Oturum ve IP sayacında yer varsa ikisine de bir kayıt ekler ve zamanını döndürür; biri doluysa
    hiçbirine eklemeden TooManyRequestsError fırlatır.
    """
    keys: list[tuple[str, str]] = _keys(action, session_id, client_ip)
    with _lock:
        now: float = _now()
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
            raise TooManyRequestsError("limit_questions", limit=limit, hours=hours)
        for key in keys:
            _events.setdefault(key, deque()).append(now)
        return now


def _release(action: str, session_id: str, client_ip: str, stamp: float) -> None:
    """_consume'un eklediği kaydı geri alır."""
    with _lock:
        for key in _keys(action, session_id, client_ip):
            if stamp in _events.get(key, ()):
                _events[key].remove(stamp)
