"""YouTube'un kendi altyazısı: altyazı seçimi, indirme ve metin temizliği (youtube-transcript-api)."""
import logging
import re

import requests
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api import _errors as transcript_errors

from core.config import settings
from core.errors import InvalidInputError, YouTubeBlockedError, YouTubeTextUnavailableError

logger = logging.getLogger(__name__)

_SOUND_TAG = re.compile(r"\[[^\[\]]{1,40}\]")           # [Müzik], [Applause], [Alkış]
_SPEAKER_MARK = re.compile(r"(?:^|\s)>>+\s*")           # konuşmacı değişimi: ">> "
_MUSIC_SYMBOLS = re.compile(r"[♪♫♬🎵🎶]+")


class _TimeoutSession(requests.Session):
    """Her isteğe varsayılan zaman aşımı veren oturum (kütüphanenin kendi zaman aşımı yok)."""

    def request(self, *args, **kwargs):
        kwargs.setdefault("timeout", settings.YOUTUBE_TRANSCRIPT_TIMEOUT_SECONDS)
        return super().request(*args, **kwargs)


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


def choose_track(tracks: list[tuple[str, bool]], video_language: str | None) -> int | None:
    """
    Altyazı listesinden ((dil kodu, otomatik mi) çiftleri) kullanılacak olanın sırasını seçer; yoksa None.
    Sıra: videonun dilinde elle yazılmış, videonun dilinde otomatik, (video dili bilinmiyorsa ya da o dilde
    altyazı yoksa) herhangi bir elle yazılmış; bilinmeyen dilde İngilizce öncelikli. Çeviri altyazı yoktur.
    """
    def first(manual: bool, language: str | None = None) -> int | None:
        for index, (code, generated) in enumerate(tracks):
            if generated == (not manual) and (language is None or _base_language(code) == language):
                return index
        return None

    if video_language:
        for manual in (True, False):
            index = first(manual, video_language)
            if index is not None:
                return index
    english: int | None = first(True, "en")
    if not video_language and english is not None:
        return english
    manual_any: int | None = first(True)
    if manual_any is not None:
        return manual_any
    # Video dili bilinmiyorsa yalnızca otomatik altyazı kalmıştır: o videonun kendi dilindedir
    return None if video_language else first(False)


def fetch_caption_lines(video_id: str, video_language: str | None) -> list[dict] | None:
    """
    Videonun altyazısını {"page_number": saniye, "text": satır} satırları olarak döndürür; kullanılabilir
    altyazı yoksa (kapalı, hiç yok) None. IP engeli YouTubeBlockedError, içerikle ilgili sorunlar
    InvalidInputError, diğer hatalar YouTubeTextUnavailableError fırlatır.
    """
    try:
        transcripts: list = list(YouTubeTranscriptApi(http_client=_TimeoutSession()).list(video_id))
        index: int | None = choose_track([(item.language_code, item.is_generated) for item in transcripts], video_language)
        if index is None:
            return None
        snippets = transcripts[index].fetch().snippets
    except (transcript_errors.TranscriptsDisabled, transcript_errors.NoTranscriptFound):
        return None
    except (transcript_errors.RequestBlocked, transcript_errors.PoTokenRequired) as error:
        raise YouTubeBlockedError(f"altyazı: {type(error).__name__}") from error
    except transcript_errors.AgeRestricted as error:
        raise InvalidInputError("youtube_age_restricted") from error
    except (transcript_errors.VideoUnavailable, transcript_errors.VideoUnplayable,
            transcript_errors.InvalidVideoId) as error:
        raise InvalidInputError("youtube_unavailable") from error
    except (transcript_errors.CouldNotRetrieveTranscript, requests.RequestException) as error:
        raise YouTubeTextUnavailableError(f"altyazı: {type(error).__name__}") from error

    lines: list[dict] = []
    for snippet in snippets:
        text: str = clean_caption_text(snippet.text)
        if text:
            lines.append({"page_number": max(0, int(snippet.start)), "text": text})
    return lines
