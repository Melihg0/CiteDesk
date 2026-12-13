"""
YouTube kaynağı: adres ayrıştırma, engel beklemesi ve videonun metnini bulma akışı. Önce video bilgisi
(yt-dlp), sonra videonun kendi altyazısı (yt-dlp); altyazı yoksa sesi indirilip Whisper'a gönderilir.
"""
import logging
import math
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit

from core.config import settings
from core.errors import InvalidInputError, YouTubeBlockedError, YouTubeTextUnavailableError
from services.session.limits import charge_active_parts
from services.sources.source_types import ExtractedSource
from services.sources.youtube_download import (
    audio_workdir,
    check_info_is_usable,
    download_audio,
    fetch_video_info,
    select_audio_format,
)
from services.sources.youtube_transcript import fetch_caption_lines
from services.sources.youtube_whisper import transcribe_to_lines

logger = logging.getLogger(__name__)

VIDEO_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{11}")
_PATH_PREFIXES: tuple[str, ...] = ("shorts", "live", "embed", "v")  # youtube.com/<önek>/<kimlik>
MAX_URL_CHARS: int = 2000

_blocked_until: float = 0.0   # time.monotonic() değeri; YouTube engeli görülünce o ana kadar YouTube'a istek atılmaz
_block_lock = threading.Lock()


def is_youtube_host(host: str) -> bool:
    """
    Adres YouTube'a mı ait: youtube.com ve bütün alt alanları (music., studio. vb.), youtu.be. Web sayfası yolu ve web araması
    bu adresleri almaz; video olarak yalnızca YOUTUBE_ALLOWED_HOSTS'takiler kabul edilir.
    """
    host = (host or "").lower().rstrip(".")
    return any(host == site or host.endswith(f".{site}") for site in ("youtube.com", "youtu.be"))


def parse_youtube_url(url: str) -> str:
    """
    Kullanıcının yazdığı adresten 11 karakterlik video kimliğini çıkarır. Yalnızca izin listesindeki alan
    adları (youtube.com, www./m. alt alanları, youtu.be) kabul edilir; kullanıcı bilgisi, farklı port, liste
    adresi ve YouTube dışı adresler InvalidInputError("youtube_url_invalid") olur.
    """
    text: str = (url or "").strip()
    if not text or len(text) > MAX_URL_CHARS:
        raise InvalidInputError("youtube_url_invalid")
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        port: int | None = parts.port
    except ValueError as error:
        raise InvalidInputError("youtube_url_invalid") from error
    host: str = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or parts.username or parts.password or port not in (None, 80, 443) \
            or host not in settings.YOUTUBE_ALLOWED_HOSTS:
        raise InvalidInputError("youtube_url_invalid")

    segments: list[str] = [segment for segment in parts.path.split("/") if segment]
    candidate: str | None = None
    if host.endswith("youtu.be"):
        candidate = segments[0] if segments else None
    elif segments[:1] == ["watch"]:
        values: list[str] = parse_qs(parts.query).get("v", [])
        candidate = values[0] if values else None
    elif len(segments) >= 2 and segments[0] in _PATH_PREFIXES:
        candidate = segments[1]
    if not candidate or not VIDEO_ID_PATTERN.fullmatch(candidate):
        raise InvalidInputError("youtube_url_invalid")
    return candidate


def check_youtube(location: str) -> tuple[None, None]:
    """İstek içindeki hızlı kontrol: yalnızca adres. Ağ işleri arka planda olduğu için sayfa ve parça yoktur."""
    parse_youtube_url(location)
    return None, None


def ensure_youtube_available() -> None:
    """Engel beklemesi sürüyorsa YouTubeBlockedError; YouTube'a hiç istek atılmaz."""
    with _block_lock:
        if time.monotonic() < _blocked_until:
            raise YouTubeBlockedError("YouTube çekimi bekletiliyor (engel sonrası)")


def _start_block_cooldown() -> None:
    global _blocked_until
    with _block_lock:
        _blocked_until = time.monotonic() + settings.YOUTUBE_BLOCK_COOLDOWN_SECONDS
    logger.warning(f"YouTube engeli görüldü; {settings.YOUTUBE_BLOCK_COOLDOWN_SECONDS // 60} dk istek atılmayacak.")


def _duration_params(duration: int, limit_seconds: int) -> dict[str, int]:
    """Süre hata mesajının parametreleri: dakika cinsinden sınır ve videonun süresi."""
    return {"limit": limit_seconds // 60, "minutes": math.ceil(duration / 60)}


def _duration_parts(seconds: int) -> int:
    """Videonun belge parçası bütçesinden düşeceği parça sayısı (en az 1)."""
    return max(1, math.ceil(seconds / settings.YOUTUBE_SECONDS_PER_PART))


def _text_length(lines: list[dict]) -> int:
    return sum(len(line["text"]) for line in lines)


def _transcribe_with_whisper(video_id: str, duration: int | None) -> list[dict]:
    """
    Videonun sesini indirir ve Whisper'a gönderir; ses işi bitince geçici dosyalar silinir. Ses biçimlerinin
    URL'leri için video bilgisi JS çalıştırıcısı açık yeniden alınır (yalnızca altyazısı olmayan videoda).
    """
    if not duration:
        raise YouTubeTextUnavailableError("video süresi bilinmediği için ses indirilemiyor")
    if duration > settings.YOUTUBE_MAX_WHISPER_SECONDS:
        raise InvalidInputError(
            "youtube_too_long_no_captions", **_duration_params(duration, settings.YOUTUBE_MAX_WHISPER_SECONDS)
        )
    audio_info: dict = fetch_video_info(video_id, for_audio=True)
    audio_format: dict | None = select_audio_format(audio_info)
    if audio_format is None:
        raise YouTubeTextUnavailableError("uygun ses biçimi bulunamadı")
    with audio_workdir() as workdir:
        audio_path: str = download_audio(video_id, audio_info, audio_format, workdir)
        return transcribe_to_lines(audio_path, None)


def _find_video_text(video_id: str) -> ExtractedSource:
    """Videonun başlığını ve zaman damgalı satırlarını bulur (altyazı, yoksa Whisper)."""
    info: dict = fetch_video_info(video_id)
    check_info_is_usable(info)
    duration: int | None = int(info.get("duration") or 0) or None
    if duration and duration > settings.YOUTUBE_MAX_CAPTION_SECONDS:
        raise InvalidInputError("youtube_too_long", **_duration_params(duration, settings.YOUTUBE_MAX_CAPTION_SECONDS))

    if duration:   # belge parçası bütçesi: altyazı ya da ses indirilmeden önce
        charge_active_parts(_duration_parts(duration))
    lines: list[dict] | None = fetch_caption_lines(info)
    # Süre bilinmiyorsa (süre alanı boş) sınır ve parça bütçesi son altyazının zamanıyla uygulanır
    if lines and not duration:
        if lines[-1]["page_number"] > settings.YOUTUBE_MAX_CAPTION_SECONDS:
            raise InvalidInputError(
                "youtube_too_long", **_duration_params(lines[-1]["page_number"], settings.YOUTUBE_MAX_CAPTION_SECONDS)
            )
        charge_active_parts(_duration_parts(lines[-1]["page_number"]))
    # Yalnızca ses etiketlerinden ([Müzik]) oluşan altyazı metin sayılmaz
    if not lines or _text_length(lines) < settings.YOUTUBE_MIN_TEXT_CHARS:
        lines = _transcribe_with_whisper(video_id, duration)
    text_length: int = _text_length(lines)
    if text_length < settings.YOUTUBE_MIN_TEXT_CHARS:
        raise InvalidInputError("youtube_no_speech")
    if text_length > settings.YOUTUBE_MAX_TEXT_CHARS:
        raise InvalidInputError("youtube_too_much_text", limit=settings.YOUTUBE_MAX_TEXT_CHARS)
    return ExtractedSource(lines, info.get("title"))


def extract_youtube(location: str) -> ExtractedSource:
    """
    Arka plan işi: adresteki videonun başlığını ve metin satırlarını getirir. YouTube engeli görülürse
    YOUTUBE_BLOCK_COOLDOWN_SECONDS boyunca yeni YouTube işi başlatılmaz.
    """
    video_id: str = parse_youtube_url(location)
    ensure_youtube_available()
    try:
        return _find_video_text(video_id)
    except YouTubeBlockedError:
        _start_block_cooldown()
        raise
