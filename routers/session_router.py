"""Oturumun HTTP tarafı: cookie'yi okuyup yazan ara katman, diğer router'ların bağımlılıkları ve oturum endpoint'i."""
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool

from core.config import settings
from core.deadline import now
from core.errors import ForbiddenError
from core.messages import normalize_language
from models.schemas import SessionResponse
from services.session.lifecycle import resolve_session
from services.session.limits import get_usage, normalize_ip

router = APIRouter(prefix="/api/session", tags=["Session"])
WRITE_METHODS: tuple[str, ...] = ("POST", "PUT", "PATCH", "DELETE")
SAME_SITE_FETCHES: tuple[str, ...] = ("same-origin", "none")


async def attach_session(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """
    Her /api isteğine bir oturum bağlar ve cookie'nin ömrünü uzatır. Cookie burada yazıldığı için
    hata cevaplarında ve dosya cevaplarında da gider.
    """
    if not request.url.path.startswith("/api/"):
        return await call_next(request)

    request.state.started_at = now()  # süre bütçesi isteğin geldiği andan sayılır
    session_id: str = await run_in_threadpool(resolve_session, request.cookies.get(settings.SESSION_COOKIE_NAME))
    request.state.session_id = session_id
    response: Response = await call_next(request)
    response.set_cookie(
        settings.SESSION_COOKIE_NAME,
        session_id,
        max_age=settings.SESSION_TTL_SECONDS,
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "private"  # oturuma özel cevaplar ortak önbellekte tutulmasın
    return response


def ensure_same_site_write(request: Request) -> None:
    """
    Veri değiştiren istek başka bir siteden tarayıcıyla gönderildiyse ForbiddenError fırlatır. Tarayıcı Sec-Fetch-Site
    başlığını kendisi yazar (sayfa değiştiremez); başlık yoksa (eski tarayıcı) Origin'in adresi Host ile karşılaştırılır.
    İkisi de yoksa istek tarayıcı dışından gelir: başka bir sitenin ziyaretçi adına gönderdiği istek değildir.
    """
    if request.method not in WRITE_METHODS:
        return
    fetch_site: str | None = request.headers.get("sec-fetch-site")
    origin: str | None = request.headers.get("origin")
    if fetch_site is not None:
        cross_site: bool = fetch_site not in SAME_SITE_FETCHES
    else:
        cross_site = origin is not None and urlsplit(origin).netloc != request.headers.get("host")
    if cross_site:
        raise ForbiddenError("cross_site_request")


def get_session_id(request: Request) -> str:
    """İsteğin oturum kimliği (attach_session yazar)."""
    return request.state.session_id


def get_started_at(request: Request) -> float:
    """İsteğin geldiği an (attach_session yazar); süre bütçesi bundan sayılır."""
    return request.state.started_at


def get_ui_language(request: Request) -> str:
    """Arayüzün ui_lang cookie'siyle bildirdiği dil; sabit metinler bu dilde döner."""
    return normalize_language(request.cookies.get(settings.UI_LANGUAGE_COOKIE_NAME))


def get_client_ip(request: Request) -> str:
    """Sınır sayacında kullanılan istemci adresi."""
    return normalize_ip(request.client.host if request.client else None)


@router.get("", response_model=SessionResponse)
def get_session_endpoint(
    session_id: str = Depends(get_session_id), client_ip: str = Depends(get_client_ip)
) -> dict:
    """Kalan yükleme ve soru haklarını döndürür. Arayüz açılışta çağırır; oturum da böylece açılır."""
    return get_usage(session_id, client_ip)
