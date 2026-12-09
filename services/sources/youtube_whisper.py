"""Altyazısı olmayan videonun sesini Groq Whisper ile yazıya çevirir ve uydurma segmentleri ayıklar."""
import logging

from core.config import settings
from core.errors import UpstreamError, YouTubeTextUnavailableError
from services.llm.providers import transcribe_audio
from services.sources.youtube_transcript import clean_caption_text

logger = logging.getLogger(__name__)


def segments_to_lines(segments: list[dict]) -> list[dict]:
    """
    Whisper segmentlerini {"page_number": saniye, "text": satır} satırlarına çevirir. Atılanlar: kelime içermeyen
    (yalnız simge) metin, konuşma yok olasılığı yüksek ve güveni düşük segment, sıkıştırma oranı yüksek (tekrar
    döngüsü) segment ve bir öncekinin aynısı olan segment. Whisper sessizlikte ve müzikte metin uydurabilir.
    """
    lines: list[dict] = []
    for segment in segments:
        text: str = clean_caption_text(segment.get("text") or "")
        if not any(char.isalnum() for char in text):
            continue
        if (segment.get("no_speech_prob") or 0) > settings.WHISPER_MAX_NO_SPEECH_PROB \
                and (segment.get("avg_logprob") or 0) < settings.WHISPER_MIN_AVG_LOGPROB:
            continue
        if (segment.get("compression_ratio") or 0) > settings.WHISPER_MAX_COMPRESSION_RATIO:
            continue
        if lines and lines[-1]["text"].lower() == text.lower():
            continue
        lines.append({"page_number": max(0, int(segment.get("start") or 0)), "text": text})
    return lines


def is_mostly_non_speech(segments: list[dict]) -> bool:
    """
    Videonun süresinin WHISPER_NO_SPEECH_VIDEO_RATIO kadarı "şüpheli" segmentlerden (konuşma yok olasılığı yüksek
    ve güven düşük) oluşuyorsa True: sessiz ya da müzikli videoda Whisper tutarlı biçimde metin uydurur.
    """
    total: float = 0.0
    doubtful: float = 0.0
    for segment in segments:
        length: float = max(0.0, (segment.get("end") or 0) - (segment.get("start") or 0))
        total += length
        if (segment.get("no_speech_prob") or 0) > settings.WHISPER_MAX_NO_SPEECH_PROB                 and (segment.get("avg_logprob") or 0) < settings.WHISPER_DOUBTFUL_AVG_LOGPROB:
            doubtful += length
    return total > 0 and doubtful / total >= settings.WHISPER_NO_SPEECH_VIDEO_RATIO


def transcribe_to_lines(audio_path: str, language: str | None) -> list[dict]:
    """
    Ses dosyasını Whisper'a gönderir ve ayıklanmış satırları döndürür. Whisper'ın yedek modeli yoktur: hata
    olursa YouTubeTextUnavailableError; kota dolduysa ServiceBusyError olduğu gibi geçer.
    """
    try:
        segments: list[dict] = transcribe_audio(audio_path, language, settings.WHISPER_TIMEOUT_SECONDS)
    except UpstreamError as error:
        raise YouTubeTextUnavailableError(str(error)) from error
    if is_mostly_non_speech(segments):
        logger.info(f"Whisper: {len(segments)} segmentin çoğu konuşma dışı sayıldı")
        return []
    lines: list[dict] = segments_to_lines(segments)
    logger.info(f"Whisper: {len(segments)} segment, {len(lines)} satır kaldı")
    return lines
