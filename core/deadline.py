"""
Kullanıcının beklediği isteğin süre bütçesi. Dış servis çağıranlar yeni bir çağrıya başlamadan önce
kalan süreye buradan bakar. Bütçe yalnızca açıldığı istekte geçerlidir; arka plan işleri bütçesiz çalışır.
"""
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from core.errors import ServiceBusyError

# (isteğin başladığı an, bütçenin bittiği an)
_budget: ContextVar[tuple[float, float] | None] = ContextVar("request_budget", default=None)


def now() -> float:
    """Bütçe hesabında kullanılan saat."""
    return time.monotonic()


@contextmanager
def request_budget(seconds: float, started_at: float) -> Iterator[None]:
    """Blok boyunca, started_at anından başlayan seconds saniyelik bütçeyi geçerli kılar."""
    token = _budget.set((started_at, started_at + seconds))
    try:
        yield
    finally:
        _budget.reset(token)


def elapsed_seconds() -> float:
    """İsteğin başından beri geçen süre; bütçe yoksa 0."""
    budget = _budget.get()
    return now() - budget[0] if budget else 0.0


def remaining_seconds() -> float | None:
    """Kalan süre; bütçe yoksa None (süre sınırı yok)."""
    budget = _budget.get()
    return budget[1] - now() if budget else None


def require_time(seconds: float) -> None:
    """
    En fazla seconds sürecek bir çağrıya başlamadan önce çağrılır. Kalan süre buna yetmiyorsa
    ServiceBusyError fırlatır; böylece istek bütçeyi aşmaz.
    """
    remaining: float | None = remaining_seconds()
    if remaining is not None and remaining < seconds:
        raise ServiceBusyError(f"İstek süre bütçesi yetmiyor ({remaining:.0f} sn kaldı, {seconds:.0f} sn gerekli).")
