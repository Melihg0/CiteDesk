"""
YouTube'un kendi altyazısı: altyazı seçimi, yt-dlp ile indirme (json3) ve metin temizliği. Video bilgisi
(fetch_video_info) önceden alınmıştır; indirme aynı bilgiyi dosyadan yükler, YouTube'a ikinci bilgi isteği gitmez.
"""
import json
import logging
import os
import re

from core.config import settings
from core.errors import YouTubeTextUnavailableError
from services.sources.youtube_download import (
    NO_JS_ARGUMENTS,
    run_yt_dlp,
    audio_workdir,
    detect_video_language,
    raise_for_ytdlp_error,
    write_info_file,
)

logger = logging.getLogger(__name__)

_SOUND_TAG = re.compile(r"\[[^\[\]]{1,40}\]")           # [Müzik], [Applause], [Alkış]
_SPEAKER_MARK = re.compile(r"(?:^|\s)>>+\s*")           # konuşmacı değişimi: ">> "
_MUSIC_SYMBOLS = re.compile(r"[♪♫♬🎵🎶]+")
CAPTION_FORMAT: str = "json3"
_NON_CAPTION_KEYS: tuple[str, ...] = ("live_chat",)     # bitmiş canlı yayında "altyazı" listesine girer


def clean_caption_text(text: str) -> str:
    """
    Altyazı satırını temizler: ses etiketleri ([Müzik]), konuşmacı işareti (>>), müzik simgeleri atılır,
    satır sonları ve fazla boşluklar tek boşluğa iner. Metin kalmazsa boş döner.
    """
    text = _SOUND_TAG.sub(" ", text)
    text = _SPEAKER_MARK.sub(" ", text)
    text = _MUSIC_SYMBOLS.sub(" ", text)
    return " ".join(text.split())


def _base_language(code: str) -> str:
    """Dil kodunun ana dilini döndürür ("zh-Hans" → "zh")."""
    return code.split("-")[0].lower()


def _has_caption_format(formats: object) -> bool:
    """Altyazının indirilebilir biçimleri arasında json3 var mı."""
    return isinstance(formats, list) and any(isinstance(item, dict) and item.get("ext") == CAPTION_FORMAT for item in formats)


def choose_caption_track(info: dict) -> tuple[str, bool] | None:
    """
    Video bilgisinden indirilecek tek altyazıyı seçer: (yt-dlp dil anahtarı, otomatik mi); yoksa None.
    Yalnızca videonun kendi dilindeki altyazılar seçilir: elle yazılmışlar ya da otomatik altyazının özgün
    dil kaydı ("tr-orig"). Otomatik ÇEVİRİ altyazıları (aynı listedeki öbür otomatik anahtarlar) hiç seçilmez.
    Sıra: videonun dilinde elle yazılmış, videonun dilinde otomatik özgün kayıt, herhangi bir elle yazılmış
    (dil bilinmiyorsa İngilizce öncelikli). Hiçbiri yoksa None (ses Whisper'a gider).
    """
    manual: list[str] = [
        key for key, formats in (info.get("subtitles") or {}).items()
        if key not in _NON_CAPTION_KEYS and _has_caption_format(formats)
    ]
    original: str | None = next(
        (key for key, formats in (info.get("automatic_captions") or {}).items()
         if key.endswith("-orig") and _has_caption_format(formats)),
        None,
    )
    language: str | None = detect_video_language(info)
    if language:
        in_language: str | None = next((key for key in manual if _base_language(key) == language), None)
        if in_language:
            return in_language, False
        if original and _base_language(original[:-5]) == language:
            return original, True
    elif english := next((key for key in manual if _base_language(key) == "en"), None):
        return english, False
    return (manual[0], False) if manual else None


def parse_caption_events(data: dict) -> list[dict]:
    """
    json3 altyazısını {"page_number": saniye, "text": satır} satırlarına çevirir. Parçası (segs) olmayan
    olaylar ve temizlenince boş kalanlar atılır.
    """
    lines: list[dict] = []
    for event in data.get("events") or []:
        if not isinstance(event, dict) or not isinstance(event.get("segs"), list):
            continue
        text: str = clean_caption_text("".join(str(seg.get("utf8") or "") for seg in event["segs"] if isinstance(seg, dict)))
        start = event.get("tStartMs")
        if text and isinstance(start, (int, float)):
            lines.append({"page_number": max(0, int(start // 1000)), "text": text})
    return lines


def fetch_caption_lines(info: dict) -> list[dict] | None:
    """
    Videonun altyazısını (choose_caption_track'in seçtiği tek kayıt) satırlar olarak döndürür; kullanılabilir
    altyazı yoksa None. YouTube engeli YouTubeBlockedError, içerikle ilgili sorunlar InvalidInputError,
    diğer hatalar YouTubeTextUnavailableError fırlatır.
    """
    track: tuple[str, bool] | None = choose_caption_track(info)
    if track is None:
        return None
    language_key, automatic = track
    with audio_workdir() as workdir:
        result = run_yt_dlp(
            [
                *NO_JS_ARGUMENTS, "--load-info-json", write_info_file(info, workdir), "--skip-download",
                "--ignore-no-formats-error", "--write-auto-subs" if automatic else "--write-subs",
                "--sub-langs", re.escape(language_key), "--sub-format", CAPTION_FORMAT,
                "-o", os.path.join(workdir, "caption.%(ext)s"),
            ],
            settings.YOUTUBE_CAPTION_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            raise_for_ytdlp_error(result.stderr)
        files: list[str] = [name for name in os.listdir(workdir) if name.endswith(f".{CAPTION_FORMAT}")]
        if not files:
            return None
        try:
            with open(os.path.join(workdir, files[0]), encoding="utf-8") as file:
                data = json.load(file)
        except (OSError, ValueError) as error:
            raise YouTubeTextUnavailableError(f"altyazı dosyası okunamadı: {type(error).__name__}") from error
    return parse_caption_events(data) if isinstance(data, dict) else None
