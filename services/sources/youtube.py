"""
YouTube kaynağı: adres ayrıştırma, IP engeli beklemesi ve videonun metnini bulma akışı. Önce video bilgisi
(yt-dlp), sonra videonun kendi altyazısı; altyazı yoksa sesi indirilip Whisper'a gönderilir.
"""
import logging
import math
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit

import requests

from core.config import settings
from core.errors import InvalidInputError, YouTubeBlockedError, YouTubeTextUnavailableError
from services.sources.source_types import ExtractedSource
from services.sources.youtube_download import (
    audio_workdir,
    build_watch_url,
    check_info_is_usable,
    detect_video_language,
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

_blocked_until: float = 0.0   # time.monotonic() değeri; altyazı kütüphanesi engellenince o ana kadar YouTube'a istek atılmaz
_ytdlp_blocked_until: float = 0.0   # yt-dlp engellenince o ana kadar yt-dlp çağrılmaz; altyazı yolu açık kalır
_block_lock = threading.Lock()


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
    """IP engeli beklemesi sürüyorsa YouTubeBlockedError; YouTube'a hiç istek atılmaz."""
    with _block_lock:
        if time.monotonic() < _blocked_until:
            raise YouTubeBlockedError("YouTube çekimi bekletiliyor (IP engeli sonrası)")


def _start_block_cooldown() -> None:
    global _blocked_until
    with _block_lock:
        _blocked_until = time.monotonic() + settings.YOUTUBE_BLOCK_COOLDOWN_SECONDS
    logger.warning(f"YouTube IP engeli görüldü; {settings.YOUTUBE_BLOCK_COOLDOWN_SECONDS // 60} dk istek atılmayacak.")


def _start_ytdlp_cooldown() -> None:
    global _ytdlp_blocked_until
    with _block_lock:
        _ytdlp_blocked_until = time.monotonic() + settings.YOUTUBE_BLOCK_COOLDOWN_SECONDS
    logger.warning(f"yt-dlp engellendi; {settings.YOUTUBE_BLOCK_COOLDOWN_SECONDS // 60} dk yt-dlp çağrılmayacak (altyazı sürer).")


def _ytdlp_is_blocked() -> bool:
    with _block_lock:
        return time.monotonic() < _ytdlp_blocked_until


def _fetch_oembed_title(video_id: str) -> str | None:
    """Video bilgisi alınamadığında başlık için hafif yedek; her hatada (401/403, zaman aşımı) None."""
    try:
        response = requests.get(
            "https://www.youtube.com/oembed",
            params={"url": build_watch_url(video_id), "format": "json"},
            timeout=settings.YOUTUBE_OEMBED_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        title = response.json().get("title")
    except (requests.RequestException, ValueError, AttributeError):
        return None
    return title if isinstance(title, str) and title.strip() else None


def _fetch_info_or_none(video_id: str) -> dict | None:
    """
    Video bilgisini alır. İçerik nedeniyle reddedilen video (InvalidInputError) olduğu gibi fırlar. yt-dlp'nin
    çalışmaması (bozulma, zaman aşımı) ya da engellenmesi videoyu durdurmaz: None döner ve altyazı denenir;
    engelde yt-dlp bir süre hiç çağrılmaz (genel YouTube beklemesi başlamaz, o yalnızca altyazı kütüphanesinin engeline bağlı).
    """
    if _ytdlp_is_blocked():
        return None
    try:
        return fetch_video_info(video_id)
    except YouTubeBlockedError as error:
        _start_ytdlp_cooldown()
        logger.warning(f"Video bilgisi engellendi, yalnızca altyazı denenecek: {error}")
        return None
    except YouTubeTextUnavailableError as error:
        logger.warning(f"Video bilgisi alınamadı, yalnızca altyazı denenecek: {error}")
        return None


def _duration_params(duration: int, limit_seconds: int) -> dict[str, int]:
    """Süre hata mesajının parametreleri: dakika cinsinden sınır ve videonun süresi."""
    return {"limit": limit_seconds // 60, "minutes": math.ceil(duration / 60)}


def _text_length(lines: list[dict]) -> int:
    return sum(len(line["text"]) for line in lines)


def _transcribe_with_whisper(video_id: str, info: dict | None, duration: int | None) -> list[dict]:
    """Videonun sesini indirir ve Whisper'a gönderir; ses işi bitince geçici dosyalar silinir."""
    if info is None or not duration:
        raise YouTubeTextUnavailableError("video bilgisi olmadığı için ses indirilemiyor")
    if duration > settings.YOUTUBE_MAX_WHISPER_SECONDS:
        raise InvalidInputError(
            "youtube_too_long_no_captions", **_duration_params(duration, settings.YOUTUBE_MAX_WHISPER_SECONDS)
        )
    audio_format: dict | None = select_audio_format(info)
    if audio_format is None:
        raise YouTubeTextUnavailableError("uygun ses biçimi bulunamadı")
    with audio_workdir() as workdir:
        try:
            audio_path: str = download_audio(video_id, info, audio_format, workdir)
        except YouTubeBlockedError as error:
            _start_ytdlp_cooldown()
            raise YouTubeTextUnavailableError(str(error)) from error
        return transcribe_to_lines(audio_path, None)


def _find_video_text(video_id: str) -> ExtractedSource:
    """Videonun başlığını ve zaman damgalı satırlarını bulur (altyazı, yoksa Whisper)."""
    info: dict | None = _fetch_info_or_none(video_id)
    duration: int | None = None
    language: str | None = None
    title: str | None = None
    if info is not None:
        check_info_is_usable(info)
        duration = int(info.get("duration") or 0) or None
        language = detect_video_language(info)
        title = info.get("title")
        if duration and duration > settings.YOUTUBE_MAX_CAPTION_SECONDS:
            raise InvalidInputError("youtube_too_long", **_duration_params(duration, settings.YOUTUBE_MAX_CAPTION_SECONDS))
    else:
        title = _fetch_oembed_title(video_id)

    lines: list[dict] | None = fetch_caption_lines(video_id, language)
    # Süre bilinmiyorsa (bilgi yok ya da süre alanı boş) sınır son altyazının zamanıyla uygulanır
    if lines and not duration and lines[-1]["page_number"] > settings.YOUTUBE_MAX_CAPTION_SECONDS:
        raise InvalidInputError(
            "youtube_too_long", **_duration_params(lines[-1]["page_number"], settings.YOUTUBE_MAX_CAPTION_SECONDS)
        )
    # Yalnızca ses etiketlerinden ([Müzik]) oluşan altyazı metin sayılmaz
    if not lines or _text_length(lines) < settings.YOUTUBE_MIN_TEXT_CHARS:
        lines = _transcribe_with_whisper(video_id, info, duration)
    text_length: int = _text_length(lines)
    if text_length < settings.YOUTUBE_MIN_TEXT_CHARS:
        raise InvalidInputError("youtube_no_speech")
    if text_length > settings.YOUTUBE_MAX_TEXT_CHARS:
        raise InvalidInputError("youtube_too_much_text", limit=settings.YOUTUBE_MAX_TEXT_CHARS)
    return ExtractedSource(lines, title)


def extract_youtube(location: str) -> ExtractedSource:
    """
    Arka plan işi: adresteki videonun başlığını ve metin satırlarını getirir. IP engeli görülürse
    YOUTUBE_BLOCK_COOLDOWN_SECONDS boyunca yeni YouTube işi başlatılmaz.
    """
    video_id: str = parse_youtube_url(location)
    ensure_youtube_available()
    try:
        return _find_video_text(video_id)
    except YouTubeBlockedError:
        _start_block_cooldown()
        raise
