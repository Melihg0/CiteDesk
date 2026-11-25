from datetime import datetime
from zoneinfo import ZoneInfo
from core.config import settings
from db.sqlite_db import get_embedding_usage


class EmbeddingQuotaExhaustedError(Exception):
    """Hiçbir embedding modelinin günlük hakki istenen isi karşilamiyor."""


def get_quota_date() -> str:
    """
    Gemini günlük kotasinin o an hangi güne ait oldugunu döndürür: kota saat diliminde
    (GEMINI_QUOTA_TIMEZONE, Pasifik) bugünün tarihi, örn. "2026-11-19". Gece yarisi
    tarih degisince sayaç kendiliginden yeni gün satirina geçer.
    """
    return datetime.now(ZoneInfo(settings.GEMINI_QUOTA_TIMEZONE)).date().isoformat()


def get_remaining_texts(model_name: str) -> int | None:
    """
    Modelin bugün kalan metin hakkini (günlük limit - sayaç, en az 0) döndürür.
    Günlük sayaci tutulmayan model (Cloudflare) için None döner.
    """
    daily_limit: int | None = settings.EMBEDDING_MODELS[model_name].get("texts_per_day")
    if daily_limit is None:
        return None
    return max(0, daily_limit - get_embedding_usage(model_name, get_quota_date()))


def select_embedding_model(chunk_count: int, excluded: set[str] = frozenset()) -> str | None:
    """
    EMBEDDING_MODEL_ORDER sirasiyla, kalan hakki (sorgu payi düsüldükten sonra)
    chunk_count kadar chunk'i karşilayan ilk modeli döndürür; excluded içindeki
    (bu istekte hata veren) modeller atlanir. Hiçbiri yetmezse None.
    """
    for model_name in settings.EMBEDDING_MODEL_ORDER:
        if model_name in excluded:
            continue
        remaining: int | None = get_remaining_texts(model_name)
        if remaining is None or remaining - settings.EMBED_QUERY_DAILY_RESERVE >= chunk_count:
            return model_name
    return None


def is_daily_quota_error(error: Exception) -> bool:
    """
    Gemini'den gelen hatanin günlük kota (RPD) hatasi olup olmadigini söyler:
    HTTP 429 ve hata govdesindeki quotaId içinde "PerDay" geçiyorsa True.
    """
    return getattr(error, "code", None) == 429 and "PerDay" in str(error)
