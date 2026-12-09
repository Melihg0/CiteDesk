"""
yt-dlp ile YouTube video bilgisi ve ses indirme. yt-dlp ayrı süreçte çalışır: takılırsa zaman aşımında
sonlandırılır, belleği ayrı kalır. Kullanıcının yazdığı adres buraya gelmez; yalnızca video kimliğinden
kurulan temiz adres verilir.
"""
import json
import logging
import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from core.config import settings
from core.errors import InvalidInputError, YouTubeBlockedError, YouTubeTextUnavailableError

logger = logging.getLogger(__name__)

# yt-dlp hata metnindeki ipuçları (küçük harfe çevrilmiş metinde aranır); sıra önemlidir
_BLOCK_HINTS: tuple[str, ...] = ("not a bot", "http error 429", "too many requests", "rate-limited")
_AGE_HINTS: tuple[str, ...] = ("confirm your age", "age-restricted", "inappropriate for some users")
_NOT_PUBLIC_HINTS: tuple[str, ...] = ("members-only", "join this channel", "premium", "sign in to confirm")
_PRIVATE_HINTS: tuple[str, ...] = ("private video",)
_UNAVAILABLE_HINTS: tuple[str, ...] = (
    "video unavailable", "this video is not available", "has been removed", "account associated",
    "terminated", "does not exist", "no longer available", "blocked it",
)
_LIVE_HINTS: tuple[str, ...] = ("live event will begin", "premieres in", "is live")


def build_watch_url(video_id: str) -> str:
    """Video kimliğinden temiz izleme adresini kurar."""
    return f"https://www.youtube.com/watch?v={video_id}"


def _run_yt_dlp(arguments: list[str], timeout: int) -> subprocess.CompletedProcess:
    """
    yt-dlp'yi ayrı süreçte çalıştırır (kabuk yok, kullanıcı yapılandırması yok). Süre aşılırsa süreç
    sonlandırılır ve YouTubeTextUnavailableError fırlatılır. Çıktı UTF-8 okunur.
    """
    command: list[str] = [
        sys.executable, "-I", "-X", "utf8", "-m", "yt_dlp",
        "--ignore-config", "--no-playlist", "--no-warnings", "--no-progress",
        "--socket-timeout", str(settings.YOUTUBE_SOCKET_TIMEOUT_SECONDS),
        *arguments,
    ]
    try:
        return subprocess.run(command, capture_output=True, timeout=timeout, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as error:
        raise YouTubeTextUnavailableError(f"yt-dlp zaman aşımı ({timeout} sn)") from error
    except OSError as error:
        raise YouTubeTextUnavailableError(f"yt-dlp başlatılamadı: {error!r}") from error


def raise_for_ytdlp_error(stderr: str) -> None:
    """
    yt-dlp'nin hata metnini uygulama hatasına çevirir: IP engeli YouTubeBlockedError, içerikle ilgili
    nedenler (özel, silinmiş, yaş kısıtlı, canlı) InvalidInputError, bilinmeyen hata YouTubeTextUnavailableError.
    """
    text: str = stderr.lower()
    summary: str = stderr.strip().splitlines()[-1][:settings.LOG_ERROR_MAX_CHARS] if stderr.strip() else "boş hata"
    if any(hint in text for hint in _BLOCK_HINTS):
        raise YouTubeBlockedError(f"yt-dlp: {summary}")
    if any(hint in text for hint in _AGE_HINTS):
        raise InvalidInputError("youtube_age_restricted")
    if any(hint in text for hint in _LIVE_HINTS):
        raise InvalidInputError("youtube_live")
    if any(hint in text for hint in _PRIVATE_HINTS):
        raise InvalidInputError("youtube_unavailable")
    if any(hint in text for hint in _NOT_PUBLIC_HINTS):
        raise InvalidInputError("youtube_not_public")
    if any(hint in text for hint in _UNAVAILABLE_HINTS):
        raise InvalidInputError("youtube_unavailable")
    raise YouTubeTextUnavailableError(f"yt-dlp: {summary}")


def fetch_video_info(video_id: str) -> dict:
    """
    Videonun bilgisini (başlık, süre, canlı mı, erişim, dil, ses biçimleri) tek yt-dlp çağrısıyla alır.
    Hata varsa raise_for_ytdlp_error'un hatalarından birini fırlatır.
    """
    result = _run_yt_dlp(["-J", "--", build_watch_url(video_id)], settings.YOUTUBE_INFO_TIMEOUT_SECONDS)
    if result.returncode != 0:
        raise_for_ytdlp_error(result.stderr)
    try:
        info: dict = json.loads(result.stdout)
    except ValueError as error:
        raise YouTubeTextUnavailableError("yt-dlp çıktısı JSON değil") from error
    if not isinstance(info, dict):
        raise YouTubeTextUnavailableError("yt-dlp çıktısı beklenen biçimde değil")
    return info


def check_info_is_usable(info: dict) -> None:
    """Canlı/yaklaşan yayın, herkese açık olmayan ya da yaş kısıtlı videoyu InvalidInputError ile reddeder."""
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
        raise InvalidInputError("youtube_live")
    if info.get("availability") in ("private", "premium_only", "subscriber_only", "needs_auth"):
        raise InvalidInputError("youtube_not_public")
    if (info.get("age_limit") or 0) >= 18:
        raise InvalidInputError("youtube_age_restricted")


def detect_video_language(info: dict) -> str | None:
    """
    Videonun konuşma dilini (iki harfli küçük kod) bulur: önce videonun bildirdiği dil, yoksa otomatik
    altyazının özgün dil anahtarı ("en-orig"). Bulunamazsa None.
    """
    language: str | None = info.get("language")
    if not language:
        language = next((key[:-5] for key in (info.get("automatic_captions") or {}) if key.endswith("-orig")), None)
    return language.split("-")[0].lower() if language else None


def _estimated_bytes(audio_format: dict, duration: int | None) -> int | None:
    """Biçimin tahmini dosya boyutu: bildirilen boyut, yoksa süre x bit hızı."""
    size = audio_format.get("filesize") or audio_format.get("filesize_approx")
    if size:
        return int(size)
    if duration and audio_format.get("abr"):
        return int(duration * audio_format["abr"] * 1000 / 8)
    return None


def select_audio_format(info: dict) -> dict | None:
    """
    Whisper'ın kabul ettiği, dönüştürme gerektirmeyen en iyi düşük bit hızlı sesi seçer: yalnızca ses,
    uzantı m4a/webm, doğrudan https (HLS değil), DRC'siz, bit hızı en fazla YOUTUBE_AUDIO_MAX_KBPS.
    Çok sesli videoda özgün/varsayılan kanal tercih edilir. Uygun biçim yoksa None.
    """
    candidates: list[dict] = [
        item for item in info.get("formats") or []
        if item.get("vcodec") == "none" and item.get("acodec") not in (None, "none")
        and item.get("ext") in settings.YOUTUBE_AUDIO_EXTENSIONS
        and item.get("protocol") == "https"
        and "drc" not in (item.get("format_note") or "").lower()
        and "drc" not in (item.get("format_id") or "").lower()
        and item.get("abr")
    ]
    if not candidates:
        return None

    def note(item: dict) -> str:
        return (item.get("format_note") or "").lower()

    original: list[dict] = [item for item in candidates if "original" in note(item) or "default" in note(item)]
    if original:
        candidates = original
    else:
        candidates = [item for item in candidates if "dub" not in note(item)] or candidates

    within_limit: list[dict] = [item for item in candidates if item["abr"] <= settings.YOUTUBE_AUDIO_MAX_KBPS]
    if within_limit:
        return max(within_limit, key=lambda item: item["abr"])
    return min(candidates, key=lambda item: item["abr"])


@contextmanager
def audio_workdir() -> Iterator[str]:
    """Geçici ses klasörü açar (uploads/ dışında) ve içeride ne kaldıysa her durumda siler."""
    path: str = os.path.join(settings.YOUTUBE_AUDIO_DIR, uuid.uuid4().hex)
    os.makedirs(path, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def clear_audio_dir() -> int:
    """Açılışta çağrılır: önceki çalışmadan kalan geçici ses klasörlerini siler; silinen sayısını döndürür."""
    if not os.path.isdir(settings.YOUTUBE_AUDIO_DIR):
        return 0
    removed: int = 0
    for entry in os.scandir(settings.YOUTUBE_AUDIO_DIR):
        if entry.is_dir():
            shutil.rmtree(entry.path, ignore_errors=True)
        else:
            os.remove(entry.path)
        removed += 1
    return removed


def download_audio(video_id: str, info: dict, audio_format: dict, workdir: str) -> str:
    """
    Seçilen ses biçimini workdir'e indirir (bilgi dosyası verilir; YouTube'a ikinci bilgi isteği gitmez)
    ve dosyanın yolunu döndürür. Boyut sınırı aşılırsa ya da dosya oluşmazsa YouTubeTextUnavailableError.
    """
    estimated: int | None = _estimated_bytes(audio_format, info.get("duration"))
    if estimated and estimated > settings.YOUTUBE_AUDIO_MAX_BYTES:
        raise YouTubeTextUnavailableError(f"ses dosyası çok büyük (tahmini {estimated} bayt)")
    info_path: str = os.path.join(workdir, "info.json")
    with open(info_path, "w", encoding="utf-8") as file:
        json.dump(info, file)
    result = _run_yt_dlp(
        [
            "--load-info-json", info_path, "-f", audio_format["format_id"],
            "--max-filesize", str(settings.YOUTUBE_AUDIO_MAX_BYTES),
            "-o", os.path.join(workdir, "audio.%(ext)s"),
        ],
        settings.YOUTUBE_DOWNLOAD_TIMEOUT_SECONDS,
    )
    if result.returncode != 0:
        raise_for_ytdlp_error(result.stderr)
    files: list[str] = [name for name in os.listdir(workdir) if name.startswith("audio.")]
    if len(files) != 1:
        raise YouTubeTextUnavailableError("ses dosyası indirilemedi")
    return os.path.join(workdir, files[0])
