"""
Sohbet özeti: cevap döndükten sonra, özetlenmemiş eski mesajlar arka planda tek paragraflık özete katılır.
Sohbet modeline giden hafıza böylece "özet + son mesajlar" olur; mesajların kendisi veritabanında kalır.
"""
import contextvars
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from agents.prompts import format_summary_request, get_chat_summary_prompt
from core.config import settings
from core.errors import ExternalServiceError
from db.chats import get_chat_summary, get_unsummarized_messages, save_summary_and_mark_messages
from models.schemas import ChatSummary
from services.llm.budget import count_prompt_tokens
from services.llm.chain import call_llm

logger = logging.getLogger(__name__)

# Yükleme havuzundan ayrı: uzun süren bir yükleme özeti geciktirmez
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="chat-summary")
_lock = threading.Lock()
_running: set[str] = set()  # şu an özeti üretilen sohbetler


def schedule_summary(chat_id: str, unsummarized_count: int) -> None:
    """
    Özetlenmemiş mesaj sayısı CHAT_SUMMARY_TRIGGER_MESSAGES'a ulaştıysa özet işini arka plana verir.
    Cevap zaten kaydedilmiştir: iş verilemezse (sunucu kapanıyor) yalnızca log'a yazılır, özet sonraki
    soruda yeniden denenir.
    """
    if unsummarized_count < settings.CHAT_SUMMARY_TRIGGER_MESSAGES:
        return
    try:
        # Boş bağlam: arka plan işi isteğin süre bütçesini devralmamalı
        _executor.submit(contextvars.Context().run, _run_summary, chat_id)
    except RuntimeError as error:
        logger.warning(f"Sohbet özeti sıraya alınamadı: {error!r}")


def _run_summary(chat_id: str) -> None:
    """Arka plan işinin giriş noktası: beklenmeyen hata log'a yazılır, sessizce kaybolmaz."""
    try:
        update_chat_summary(chat_id)
    except Exception:
        logger.exception(f"Sohbet özeti güncellenemedi (chat_id={chat_id})")


def update_chat_summary(chat_id: str) -> None:
    """
    Özetlenmemiş mesaj sayısı CHAT_SUMMARY_TRIGGER_MESSAGES'a ulaştıysa son CHAT_MEMORY_KEEP_MESSAGES
    dışındakileri özete katar ve işaretler. Model hata verirse hiçbir şey değişmez. Aynı sohbet için
    süren bir iş varsa ikincisi bir şey yapmadan döner.
    """
    with _lock:
        if chat_id in _running:
            return
        _running.add(chat_id)
    try:
        pending: list[dict] = get_unsummarized_messages(chat_id)
        if len(pending) < settings.CHAT_SUMMARY_TRIGGER_MESSAGES:
            return
        previous: str = get_chat_summary(chat_id)
        batch: list[dict] = _select_batch(previous, pending[:-settings.CHAT_MEMORY_KEEP_MESSAGES])
        try:
            result, _ = call_llm(
                "helper",
                build_summary_messages(previous, batch),
                ChatSummary,
                max_completion_tokens=settings.CHAT_SUMMARY_MAX_COMPLETION_TOKENS,
                temperature=settings.CHAT_SUMMARY_TEMPERATURE,
                timeout_seconds=settings.LLM_BACKGROUND_TIMEOUT_SECONDS,
            )
        except ExternalServiceError as error:
            logger.warning(f"Sohbet özeti üretilemedi (chat_id={chat_id}): {error!r}")
            return
        summary: str = " ".join(result.summary.split())[:settings.CHAT_SUMMARY_MAX_CHARS]
        if not summary:  # boş özetle mesajlar işaretlenirse bilgi kaybolur
            logger.warning(f"Sohbet özeti boş döndü (chat_id={chat_id})")
            return
        if save_summary_and_mark_messages(chat_id, summary, batch[-1]["id"]):
            logger.info(f"Sohbet özeti güncellendi: {len(batch)} mesaj, {len(summary.split())} kelime")
    finally:
        with _lock:
            _running.discard(chat_id)


def _select_batch(previous_summary: str, messages: list[dict]) -> list[dict]:
    """
    Özete bu turda katılacak mesajlar: istek CHAT_SUMMARY_MAX_INPUT_TOKENS'a sığana kadar en yeniler
    çift çift dışarıda bırakılır (birikmiş mesajlar sonraki turlarda özetlenir). En az bir soru-cevap kalır.
    """
    batch: list[dict] = messages
    while (
        len(batch) > 2
        and count_prompt_tokens(build_summary_messages(previous_summary, batch))
        > settings.CHAT_SUMMARY_MAX_INPUT_TOKENS
    ):
        batch = batch[:-2]
    return batch


def build_summary_messages(previous_summary: str, messages: list[dict]) -> list[dict]:
    """Önceki özet ve özete katılacak mesajlardan model isteğini kurar."""
    return [
        {"role": "system", "content": get_chat_summary_prompt()},
        {
            "role": "user",
            "content": format_summary_request(previous_summary, messages, settings.CHAT_MEMORY_MESSAGE_MAX_CHARS),
        },
    ]


def wait_for_pending_summaries() -> None:
    """Sıradaki özet işleri bitene kadar bekler (testler ve ölçüm betiği için)."""
    _executor.submit(lambda: None).result()


def shutdown_summaries() -> None:
    """Sırada bekleyen özet işlerini iptal eder; çalışan iş bitene kadar süreç kapanmaz."""
    _executor.shutdown(wait=False, cancel_futures=True)
