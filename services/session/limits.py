"""
Oturum ve IP başına yükleme, belge parçası, soru, hukuk analizi ve reddedilen yükleme sınırları (ve bütün ziyaretçiler
için hukuk analizi sınırı): kayan pencere sayaçları. Bellekte tutulur (tek worker), sunucu yeniden başlayınca sıfırlanır.
Belge ya da sohbet silmek hakkı geri vermez.
"""
import ipaddress
import math
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from core.config import settings
from core.errors import CostlyInputError, FileTooLargeError, InvalidInputError, TooManyRequestsError

UPLOAD: str = "upload"
PARTS: str = "parts"  # belge parçası bütçesi (PDF sayfası, YouTube süre dilimi, web chunk'ı); kayıtlar miktar taşır
QUESTION: str = "question"
ANALYSIS: str = "analysis"  # oturum ve IP başına hukuk analizi
ANALYSIS_GLOBAL: str = "analysis_global"  # bütün ziyaretçiler için tek anahtar
REJECTED_UPLOAD: str = "rejected_upload"  # dosyası ya da adresi reddedilen yükleme (hak geri verilse de sayılır)
_GLOBAL_KEY: str = "global"


@dataclass
class UploadTicket:
    """
    Ayrılan yükleme hakkının ve harcanan belge parçalarının kaydı: kabul edilmeyen ya da arka planda işlenemeyen
    belgenin hakları bununla geri verilir. part_entries: charge_parts'ın sayaca yazdığı kayıtlar (geri alınırken aynı nesne aranır).
    """

    session_id: str
    client_ip: str
    stamp: float
    part_entries: list[float] = field(default_factory=list)


@dataclass(frozen=True)
class AnalysisTicket:
    """Ayrılan hukuk analizi hakkının kaydı: başarısız analizin hakkı bununla geri verilir."""

    session_id: str
    client_ip: str
    stamp: float


class _Weighted(float):
    """Birden çok birim harcayan kayıt: zaman damgası gibi davranır, miktarı amount alanında taşır."""

    amount: int

    def __new__(cls, stamp: float, amount: int) -> "_Weighted":
        entry = super().__new__(cls, stamp)
        entry.amount = amount
        return entry


# (işlem, anahtar) -> penceredeki kullanım zamanları, eskiden yeniye
_events: dict[tuple[str, str], deque[float]] = {}
# Arka planda çalışan yüklemenin hakkı: kaynak türü, metnin uzunluğunu ancak getirince öğrenir
_active_ticket: ContextVar[UploadTicket | None] = ContextVar("active_upload_ticket", default=None)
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
    Bir yükleme hakkı ayırır ve kaydını (sınırlar kapalıysa None) verir; hak, belge parçası bütçesi ya da reddedilen yükleme payı bitmişse
    TooManyRequestsError. Blok hata verirse (yükleme kabul edilmezse) hak ve blokta harcanan belge parçaları geri bırakılır;
    CostlyInputError'da hak bırakılmaz. Girdisi reddedilen yükleme (InvalidInputError, FileTooLargeError) ayrıca reddedilen
    yükleme sayacına yazılır. Kabul edilip arka planda işlenemeyen yüklemenin hakları refund_failed_upload ile geri verilir.
    """
    if not settings.LIMITS_ENABLED:
        yield None
        return
    stamp: float = _consume(UPLOAD, session_id, client_ip, also_check=(REJECTED_UPLOAD, PARTS))
    ticket = UploadTicket(session_id, client_ip, stamp)
    try:
        yield ticket
    except (InvalidInputError, FileTooLargeError) as error:
        _record_rejection(session_id, client_ip)
        _release_parts(ticket)
        if not isinstance(error, CostlyInputError):  # kontrolü pahalıya mal olan dosya hakkı harcar
            _release(UPLOAD, session_id, client_ip, stamp)
        raise
    except BaseException:
        release_upload(ticket)
        raise


def release_upload(ticket: UploadTicket | None) -> None:
    """
    Yükleme hakkını ve harcanan belge parçalarını geri verir; reddedilen yükleme sayacına yazmaz (ör. oturumda zaten ekli
    olan PDF). Sınırlar kapalıyken (None) bir şey yapmaz.
    """
    if ticket is None:
        return
    _release_parts(ticket)
    _release(UPLOAD, ticket.session_id, ticket.client_ip, ticket.stamp)


def refund_failed_upload(ticket: UploadTicket | None) -> None:
    """
    Arka planda işlenemeyen yüklemenin hakkını ve belge parçalarını geri verir ve reddedilen yükleme sayacına yazar (işin
    maliyeti oldu; ret sınırı bunu da sayar). Haklar zaten geri verildiyse ya da süresi geçtiyse yalnızca ret yazılır.
    Sınırlar kapalıyken (None) bir şey yapmaz.
    """
    if ticket is None:
        return
    release_upload(ticket)
    _record_rejection(ticket.session_id, ticket.client_ip)


def charge_parts(ticket: UploadTicket | None, amount: int) -> None:
    """
    Belgenin uzunluğunu (parça sayısı) kişinin 24 saatlik parça bütçesinden düşer; bütçe bitmişse ya da belge kalan
    bütçeye sığmıyorsa hiçbir şey düşmeden TooManyRequestsError. Düşülen miktar ticket'a yazılır, böylece geri verilebilir.
    """
    if ticket is None:
        return
    keys: list[tuple[str, str]] = _keys(PARTS, ticket.session_id, ticket.client_ip)
    with _lock:
        now: float = _now()
        _ensure_room(PARTS, keys, now, max(1, amount))
        ticket.part_entries.append(_append(keys, now, max(1, amount)))


@contextmanager
def use_upload_ticket(ticket: UploadTicket | None) -> Iterator[None]:
    """Bloktaki kod charge_active_parts ile ticket'ın bütçesinden düşebilir (arka plan yüklemesi bunu kurar)."""
    token = _active_ticket.set(ticket)
    try:
        yield
    finally:
        _active_ticket.reset(token)


def charge_active_parts(amount: int) -> None:
    """use_upload_ticket bloğunun ticket'ında charge_parts'ı çağırır; blok yoksa (ya da sınırlar kapalıysa) bir şey yapmaz."""
    charge_parts(_active_ticket.get(), amount)


def ensure_upload_room(session_id: str, client_ip: str) -> None:
    """
    Yükleme hakkı, belge parçası bütçesi ya da reddedilen yükleme payı bitmişse TooManyRequestsError; hiçbir şey ayırmaz.
    Yükleme gövdesi okunmadan önce çağrılır (asıl ayırma reserve_upload'da).
    """
    if not settings.LIMITS_ENABLED:
        return
    with _lock:
        now: float = _now()
        _ensure_room(REJECTED_UPLOAD, _keys(REJECTED_UPLOAD, session_id, client_ip), now)
        _ensure_room(UPLOAD, _keys(UPLOAD, session_id, client_ip), now)
        _ensure_room(PARTS, _keys(PARTS, session_id, client_ip), now)


def count_question(session_id: str, client_ip: str) -> None:
    """Bir soru hakkı harcar; hak yoksa TooManyRequestsError. Sonraki hatalarda hak geri verilmez."""
    if settings.LIMITS_ENABLED:
        _consume(QUESTION, session_id, client_ip)


@contextmanager
def reserve_analysis(session_id: str, client_ip: str) -> Iterator[AnalysisTicket | None]:
    """
    Bir hukuk analizi hakkı ayırır (oturum + IP başına ve bütün ziyaretçiler için) ve kaydını (sınırlar kapalıysa None)
    verir; hak yoksa TooManyRequestsError. Blok hata verirse (analiz başlatılamazsa) hak geri bırakılır. Başlayıp başarısız
    olan analizin hakkı refund_failed_analysis ile geri verilir.
    """
    if not settings.LIMITS_ENABLED:
        yield None
        return
    with _lock:
        now: float = _now()
        _ensure_room(ANALYSIS, _keys(ANALYSIS, session_id, client_ip), now)
        _ensure_room(ANALYSIS_GLOBAL, _keys(ANALYSIS_GLOBAL, session_id, client_ip), now)
        _append(_keys(ANALYSIS, session_id, client_ip) + _keys(ANALYSIS_GLOBAL, session_id, client_ip), now)
    ticket = AnalysisTicket(session_id, client_ip, now)
    try:
        yield ticket
    except BaseException:
        refund_failed_analysis(ticket)
        raise


def refund_failed_analysis(ticket: AnalysisTicket | None) -> None:
    """Başarısız analizin hakkını (kişi başına ve genel) geri verir. Sınırlar kapalıyken (None) bir şey yapmaz."""
    if ticket is None:
        return
    _release(ANALYSIS, ticket.session_id, ticket.client_ip, ticket.stamp)
    _release(ANALYSIS_GLOBAL, ticket.session_id, ticket.client_ip, ticket.stamp)


def get_usage(session_id: str, client_ip: str) -> dict:
    """
    Kalan yükleme, soru ve hukuk analizi haklarını döndürür. reset_in_seconds, kalan hakkın bir artacağı ana kadar
    geçecek süredir; hiç kullanım yoksa None. Belge parçası bütçesi ve genel analiz sınırı kullanıcıya gösterilmez.
    """
    with _lock:
        now: float = _now()
        usage: dict = {
            "limits_enabled": settings.LIMITS_ENABLED,
            "window_hours": settings.LIMIT_WINDOW_SECONDS // 3600,
        }
        for name, action in (("uploads", UPLOAD), ("questions", QUESTION), ("analyses", ANALYSIS)):
            limit: int = _limit_of(action)
            windows: list[deque[float]] = [_active(key, now) for key in _keys(action, session_id, client_ip)]
            remaining: int = max(0, limit - max(_used(window) for window in windows))
            # Oturum ve IP'den hangisi daha doluysa hak onun en eski kaydı düşünce artar
            waits: list[float] = [
                window[0] + settings.LIMIT_WINDOW_SECONDS - now
                for window in windows
                if window and limit - _used(window) <= remaining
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
        PARTS: settings.LIMIT_PARTS,
        QUESTION: settings.LIMIT_QUESTIONS,
        ANALYSIS: settings.LIMIT_ANALYSES,
        ANALYSIS_GLOBAL: settings.LIMIT_ANALYSES_GLOBAL,
        REJECTED_UPLOAD: settings.LIMIT_REJECTED_UPLOADS,
    }[action]


def _keys(action: str, session_id: str, client_ip: str) -> list[tuple[str, str]]:
    if action == ANALYSIS_GLOBAL:
        return [(action, _GLOBAL_KEY)]
    return [(action, f"session:{session_id}"), (action, f"ip:{client_ip}")]


def _used(window: deque[float]) -> int:
    """Penceredeki toplam kullanım: her kayıt bir birim, miktar taşıyan kayıt miktarı kadar."""
    return sum(getattr(entry, "amount", 1) for entry in window)


def _active(key: tuple[str, str], now: float) -> deque[float]:
    """Anahtarın penceredeki kayıtlarını döndürür; süresi geçenleri atar. Kilit altında çağrılır."""
    window: deque[float] = _events.get(key, deque())
    while window and window[0] <= now - settings.LIMIT_WINDOW_SECONDS:
        window.popleft()
    if not window:
        _events.pop(key, None)
    return window


def _consume(action: str, session_id: str, client_ip: str, also_check: tuple[str, ...] = ()) -> float:
    """
    Oturum ve IP sayacında yer varsa ikisine de bir kayıt ekler ve zamanını döndürür; biri doluysa
    hiçbirine eklemeden TooManyRequestsError fırlatır. also_check'teki sayaçların da dolu olmaması gerekir
    (onlara kayıt eklenmez).
    """
    keys: list[tuple[str, str]] = _keys(action, session_id, client_ip)
    with _lock:
        now: float = _now()
        for checked in also_check:
            _ensure_room(checked, _keys(checked, session_id, client_ip), now)
        _ensure_room(action, keys, now)
        _append(keys, now)
        return now


def _ensure_room(action: str, keys: list[tuple[str, str]], now: float, amount: int = 1) -> None:
    """
    Anahtarlardan birinde amount birimlik yer yoksa işlemin mesajıyla TooManyRequestsError fırlatır; saat, yerin
    açılacağı ana kadar geçecek süredir. Kilit altında çağrılır.
    """
    limit: int = _limit_of(action)
    waits: list[float] = []
    exhausted: bool = False
    for key in keys:
        window: deque[float] = _active(key, now)
        used: int = _used(window)
        if used + amount > limit:
            waits.append(_wait_for_room(window, limit, amount, now))
            exhausted = exhausted or used >= limit
    if not waits:
        return
    hours: int = max(1, math.ceil(max(waits) / 3600))
    if action == PARTS and exhausted:
        raise TooManyRequestsError("limit_parts", hours=hours)
    if action == PARTS:
        raise TooManyRequestsError("limit_parts_document", hours=hours)
    if action == UPLOAD:
        raise TooManyRequestsError("limit_uploads", limit=limit, hours=hours)
    if action == REJECTED_UPLOAD:
        raise TooManyRequestsError("limit_rejected_uploads", limit=limit, hours=hours)
    if action == ANALYSIS:
        raise TooManyRequestsError("limit_analyses", limit=limit, hours=hours)
    if action == ANALYSIS_GLOBAL:
        raise TooManyRequestsError("limit_analyses_global", hours=hours)
    raise TooManyRequestsError("limit_questions", limit=limit, hours=hours)


def _wait_for_room(window: deque[float], limit: int, amount: int, now: float) -> float:
    """
    Pencereye amount birimlik yer açılana kadar geçecek saniye: en eski kayıtlar sırayla süresi dolarken boşalan miktar
    gereken miktara ulaştığı an. Hiçbir zaman yetmiyorsa (amount sınırı aşıyor) pencerenin tamamı.
    """
    needed: int = _used(window) + amount - limit
    freed: int = 0
    for entry in window:
        freed += getattr(entry, "amount", 1)
        if freed >= needed:
            return entry + settings.LIMIT_WINDOW_SECONDS - now
    return float(settings.LIMIT_WINDOW_SECONDS)


def _record_rejection(session_id: str, client_ip: str) -> None:
    """Reddedilen yüklemeyi oturum ve IP sayacına sınıra bakmadan yazar."""
    with _lock:
        _append(_keys(REJECTED_UPLOAD, session_id, client_ip), _now())


def _append(keys: list[tuple[str, str]], now: float, amount: int = 1) -> float:
    """
    Anahtarlara kayıt ekler (amount birden büyükse miktar taşıyan kayıt) ve eklenen kaydı döndürür; son süpürmeden bu yana
    aralık geçtiyse önce bütün anahtarların süresi geçen kayıtlarını atar (bir daha istek göndermeyen istemcinin anahtarı
    bellekte kalmasın). Kilit altında çağrılır.
    """
    global _last_sweep
    if now - _last_sweep >= settings.LIMIT_SWEEP_INTERVAL_SECONDS:
        for key in list(_events):
            _active(key, now)
        _last_sweep = now
    entry: float = now if amount == 1 else _Weighted(now, amount)
    for key in keys:
        _events.setdefault(key, deque()).append(entry)
    return entry


def _release(action: str, session_id: str, client_ip: str, stamp: float) -> None:
    """_consume'un eklediği kaydı geri alır."""
    with _lock:
        _remove(_keys(action, session_id, client_ip), stamp)


def _release_parts(ticket: UploadTicket) -> None:
    """Ticket'ın harcadığı belge parçası kayıtlarını geri alır."""
    with _lock:
        keys: list[tuple[str, str]] = _keys(PARTS, ticket.session_id, ticket.client_ip)
        for entry in ticket.part_entries:
            for key in keys:
                window: deque[float] = _events.get(key, deque())
                for index, candidate in enumerate(window):
                    if candidate is entry:   # aynı anda yazılmış başka kayıtla karışmasın: nesnenin kendisi aranır
                        del window[index]
                        break
                if key in _events and not window:
                    del _events[key]
        ticket.part_entries.clear()


def _remove(keys: list[tuple[str, str]], stamp: float) -> None:
    """Anahtarlardaki zaman damgası stamp olan kaydı siler. Kilit altında çağrılır."""
    for key in keys:
        if stamp in _events.get(key, ()):
            _events[key].remove(stamp)
            if not _events[key]:
                del _events[key]
