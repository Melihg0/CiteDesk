"""
Anonim oturumun yaşam döngüsü: cookie'deki kimliği oturuma çevirme ve süresi dolan oturumların
verisini silen arka plan iş parçacığı. Aynı iş parçacığı belli aralıkla Qdrant'tan okuma yapar.
"""
import logging
import secrets
import threading
import time

from core.config import settings
from db.documents import list_documents
from db.sessions import (
    create_session,
    delete_session,
    get_expired_session_ids,
    get_session_idle_seconds,
    touch_session,
)
from services.sources.library import remove_document
from services.vector.qdrant import read_one_point_per_collection

logger = logging.getLogger(__name__)

_stop_event = threading.Event()
_cleanup_thread: threading.Thread | None = None


def resolve_session(cookie_value: str | None) -> str:
    """
    Cookie'deki kimlik geçerli bir oturumsa onu döndürür ve gerekirse son etkinliği yeniler; yoksa,
    bilinmiyorsa ya da süresi dolmuşsa yeni oturum açıp onun kimliğini döndürür. Tanıtım belgelerinin sistem oturumu
    cookie'den hiçbir zaman kabul edilmez.
    Geliştirmede sabit test oturumu her zaman geçerlidir.
    """
    is_test_session: bool = settings.IS_DEVELOPMENT and cookie_value == settings.DEV_TEST_SESSION_ID
    if cookie_value == settings.INTRO_SESSION_ID:   # tanıtım belgelerinin sahibi hiçbir ziyaretçiye verilmez
        cookie_value = None
    if cookie_value:
        idle: int | None = get_session_idle_seconds(cookie_value)
        if idle is not None and (idle < settings.SESSION_TTL_SECONDS or is_test_session):
            if idle >= settings.SESSION_TOUCH_INTERVAL_SECONDS:
                touch_session(cookie_value)
            return cookie_value

    session_id: str = cookie_value if is_test_session else secrets.token_urlsafe(32)
    create_session(session_id)
    return session_id


def purge_expired_sessions() -> int:
    """
    Süresi dolan oturumların belgelerini (Qdrant noktaları, dosya, kayıt), sohbetlerini ve kendisini siler. Tanıtım
    belgelerinin sistem oturumu silinmez.
    İşlenen belgesi olan ya da silinirken hata veren oturum sonraki tura kalır. Silinen oturum sayısını döndürür.
    """
    deleted: int = 0
    for session_id in get_expired_session_ids(settings.SESSION_TTL_SECONDS):
        # Yerelde ortam ayarı unutulsa bile test belgeleri (ve ortak Qdrant'taki noktaları) silinmesin
        if session_id in (settings.DEV_TEST_SESSION_ID, settings.INTRO_SESSION_ID):
            continue
        try:
            documents: list[dict] = list_documents(session_id)
            if any(doc["status"] == settings.DOC_STATUS_PROCESSING for doc in documents):
                continue
            for document in documents:
                remove_document(document)
            delete_session(session_id)
            deleted += 1
        except Exception:
            # Kimlik giriş anahtarı yerine geçtiği için log'a yalnızca başı yazılır
            logger.exception(f"Oturum temizlenemedi (oturum={session_id[:6]}), sonraki turda denenecek.")
    return deleted


def start_cleanup() -> None:
    """Temizlik iş parçacığını başlatır: hemen bir tur, sonra CLEANUP_INTERVAL_SECONDS aralıkla."""
    global _cleanup_thread
    _stop_event.clear()
    _cleanup_thread = threading.Thread(target=_run_cleanup, name="session-cleanup", daemon=True)
    _cleanup_thread.start()


def stop_cleanup() -> None:
    """Temizlik iş parçacığını durdurur; çalışmıyorsa bir şey yapmaz."""
    global _cleanup_thread
    _stop_event.set()
    if _cleanup_thread:
        _cleanup_thread.join(timeout=5)
        _cleanup_thread = None


def keep_vector_store_active(last_read: float | None) -> float | None:
    """
    Son başarılı okumadan QDRANT_KEEPALIVE_INTERVAL_SECONDS geçtiyse (ya da hiç okunmadıysa) Qdrant'tan
    okur. Son başarılı okumanın zamanını döndürür; hata log'a yazılır ve sonraki turda yeniden denenir.
    """
    if last_read is not None and time.monotonic() - last_read < settings.QDRANT_KEEPALIVE_INTERVAL_SECONDS:
        return last_read
    try:
        read_one_point_per_collection()
    except Exception as error:
        logger.warning(f"Qdrant okuması başarısız, sonraki turda denenecek: {error!r}")
        return last_read
    logger.info("Qdrant koleksiyonlarından okuma yapıldı.")
    return time.monotonic()


def _run_cleanup() -> None:
    """İş parçacığının döngüsü; bir turun hatası sonraki turları engellemez."""
    last_read: float | None = None
    while True:
        try:
            deleted: int = purge_expired_sessions()
            if deleted:
                logger.info(f"Süresi dolan {deleted} oturum silindi.")
        except Exception:
            logger.exception("Oturum temizliği başarısız.")
        last_read = keep_vector_store_active(last_read)
        if _stop_event.wait(settings.CLEANUP_INTERVAL_SECONDS):
            return
