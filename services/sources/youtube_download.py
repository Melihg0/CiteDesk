"""
yt-dlp ile YouTube video bilgisi ve ses indirme. yt-dlp ayrı süreçte çalışır: takılırsa zaman aşımında
süreç ağacıyla (JS çalıştırıcısı dahil) sonlandırılır, belleği ayrı kalır. Kullanıcının yazdığı adres buraya
gelmez; yalnızca video kimliğinden kurulan temiz adres verilir. Çerez dosyası varsa her çağrıya eklenir.
"""
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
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


# yt-dlp çıkışta çerez dosyasını yeniden yazar: iki yt-dlp süreci aynı anda çalışmasın
_yt_dlp_lock = threading.Lock()
# Video bilgisi ve altyazı çağrıları JS çalıştırıcısını (deno ~260 MB) hiç başlatmaz
NO_JS_ARGUMENTS: tuple[str, ...] = ("--no-js-runtimes",)


def get_cookie_file() -> str | None:
    """Çerez dosyasının yolunu döndürür; dosya yoksa (yerel geliştirme) None."""
    return settings.YOUTUBE_COOKIES_FILE if os.path.isfile(settings.YOUTUBE_COOKIES_FILE) else None


def _kill_process_tree(process: subprocess.Popen) -> None:
    """Süreci ve çocuklarını (deno gibi) öldürür: POSIX'te süreç grubu, Windows'ta taskkill /T."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, timeout=10, check=False)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        process.kill()
    except OSError:
        pass
    try:
        process.communicate(timeout=5)   # boru kapandıysa süreci toplar; yetim çocuk boruyu tutarsa takılmaz
    except (OSError, subprocess.SubprocessError):
        pass


def run_yt_dlp(arguments: list[str], timeout: int) -> subprocess.CompletedProcess:
    """
    yt-dlp'yi ayrı süreçte çalıştırır (kabuk yok, kullanıcı yapılandırması yok; çerez dosyası varsa --cookies).
    Aynı anda tek yt-dlp çalışır. Süre aşılırsa süreç ağacı sonlandırılır ve YouTubeTextUnavailableError
    fırlatılır. Çıktı UTF-8 okunur.
    """
    command: list[str] = [
        sys.executable, "-I", "-X", "utf8", "-m", "yt_dlp",
        "--ignore-config", "--no-playlist", "--no-warnings", "--no-progress",
        "--socket-timeout", str(settings.YOUTUBE_SOCKET_TIMEOUT_SECONDS),
    ]
    if cookie_file := get_cookie_file():
        command += ["--cookies", cookie_file]
    command += arguments
    group_options: dict = {} if os.name == "nt" else {"start_new_session": True}
    with _yt_dlp_lock:
        try:
            process = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
                **group_options,
            )
        except OSError as error:
            raise YouTubeTextUnavailableError(f"yt-dlp başlatılamadı: {error!r}") from error
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as error:
            _kill_process_tree(process)
            raise YouTubeTextUnavailableError(f"yt-dlp zaman aşımı ({timeout} sn)") from error
        except BaseException:
            _kill_process_tree(process)
            raise
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def raise_for_ytdlp_error(stderr: str) -> None:
    """
    yt-dlp'nin hata metnini uygulama hatasına çevirir: IP engeli YouTubeBlockedError, içerikle ilgili
    nedenler (özel, silinmiş, yaş kısıtlı, canlı) InvalidInputError, bilinmeyen hata YouTubeTextUnavailableError.
    """
    text: str = stderr.lower()
    summary: str = stderr.strip().splitlines()[-1][:settings.LOG_ERROR_MAX_CHARS] if stderr.strip() else "boş hata"
    if any(hint in text for hint in _BLOCK_HINTS):
        if "not a bot" in text and get_cookie_file():
            logger.warning("Çerez dosyası kullanılırken YouTube bot denetimi istedi; çerezin süresi dolmuş olabilir.")
        raise YouTubeBlockedError(f"yt-dlp: {summary}")
    if any(hint in text for hint in _AGE_HINTS):
        raise InvalidInputError("youtube_age_restricted")
    if any(hint in text for hint in _LIVE_HINTS):
        raise InvalidInputError("youtube_live")
    if any(hint in text for hint in _PRIVATE_HINTS + _NOT_PUBLIC_HINTS):
        raise InvalidInputError("youtube_not_public")
    if any(hint in text for hint in _UNAVAILABLE_HINTS):
        raise InvalidInputError("youtube_unavailable")
    raise YouTubeTextUnavailableError(f"yt-dlp: {summary}")


def fetch_video_info(video_id: str, *, for_audio: bool = False) -> dict:
    """
    Videonun bilgisini (başlık, süre, canlı mı, erişim, dil, altyazı listeleri) tek yt-dlp çağrısıyla alır.
    Varsayılan: JS çalıştırıcısı kapalı, biçim hatası yok sayılır (ses biçimleri çözülmez; yalnızca altyazı yolu).
    for_audio=True: JS çalıştırıcısı açık ve çözücü bileşen indirilebilir; ses biçimleri URL'leriyle gelir.
    Hata varsa raise_for_ytdlp_error'un hatalarından birini fırlatır.
    """
    if for_audio:
        arguments = ["--remote-components", settings.YOUTUBE_REMOTE_COMPONENTS, "-J"]
        timeout = settings.YOUTUBE_AUDIO_INFO_TIMEOUT_SECONDS
    else:
        arguments = [*NO_JS_ARGUMENTS, "-J", "--ignore-no-formats-error"]
        timeout = settings.YOUTUBE_INFO_TIMEOUT_SECONDS
    result = run_yt_dlp([*arguments, "--", build_watch_url(video_id)], timeout)
    if result.returncode != 0:
        raise_for_ytdlp_error(result.stderr)
    try:
        info: dict = json.loads(result.stdout)
    except ValueError as error:
        raise YouTubeTextUnavailableError("yt-dlp çıktısı JSON değil") from error
    if not isinstance(info, dict):
        raise YouTubeTextUnavailableError("yt-dlp çıktısı beklenen biçimde değil")
    return info


def write_info_file(info: dict, workdir: str) -> str:
    """Video bilgisini workdir'e yazar ve yolunu döndürür (yt-dlp --load-info-json: YouTube'a ikinci bilgi isteği gitmez)."""
    info_path: str = os.path.join(workdir, "info.json")
    with open(info_path, "w", encoding="utf-8") as file:
        json.dump(info, file)
    return info_path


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
    ve dosyanın yolunu döndürür. Biçim URL'leri bilgide hazır geldiği için (for_audio bilgisi) JS çalıştırıcısı
    gerekmez. Boyut sınırı aşılırsa ya da dosya oluşmazsa YouTubeTextUnavailableError.
    """
    estimated: int | None = _estimated_bytes(audio_format, info.get("duration"))
    if estimated and estimated > settings.YOUTUBE_AUDIO_MAX_BYTES:
        raise YouTubeTextUnavailableError(f"ses dosyası çok büyük (tahmini {estimated} bayt)")
    result = run_yt_dlp(
        [
            "--load-info-json", write_info_file(info, workdir), "-f", audio_format["format_id"],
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
