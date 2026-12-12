import logging
import math
import threading
import time
from core.config import settings
from core.deadline import remaining_seconds
from core.errors import EmbeddingRateLimitError
from services.llm.budget import count_tokens

logger = logging.getLogger(__name__)
WINDOW_SECONDS: float = 60.0

# model adı -> son 60 saniyedeki gönderimler: (zaman, token, metin sayısı)
_usage_log: dict[str, list[tuple[float, int, int]]] = {}
_lock = threading.Lock()


def estimate_embedding_tokens(text: str) -> int:
    """
    Metnin Gemini embedding token tahmini; dakikalık bütçenin birimi. Gemini her rakamı ayrı token sayar,
    o200k ise rakamları üçerli gruplar: rakam başına EMBED_EXTRA_TOKENS_PER_DIGIT eklenir.
    """
    digits: int = sum(char.isdigit() for char in text)
    return count_tokens(text) + math.ceil(digits * settings.EMBED_EXTRA_TOKENS_PER_DIGIT)


def take_embedding_budget(model_name: str, token_costs: list[int], is_query: bool) -> int:
    """
    Model için son 60 saniyelik token ve metin bütçesine bakar. token_costs sıradaki
    chunk'ların token tahminleridir (estimate_embedding_tokens); baştan başlayarak bütçeye sığan chunk sayısını
    kayda yazar ve döndürür (en az 1). Hiç sığmıyorsa en eski kayıt pencereden çıkana
    kadar bekler. Belge yüklemesi (is_query=False) sorgu payını kullanamaz; sorgu ise
    EMBED_QUERY_MAX_WAIT_SECONDS (ve isteğin kalan süresi) içinde bütçe bulamazsa
    EmbeddingRateLimitError fırlatır.
    """
    limits: dict = settings.EMBEDDING_MODELS[model_name]
    max_tokens: int = limits["tokens_per_minute"]
    max_texts: int = limits["texts_per_minute"]
    if not is_query:
        max_tokens -= settings.EMBED_QUERY_RESERVE_TOKENS
        max_texts -= settings.EMBED_QUERY_RESERVE_TEXTS

    max_wait: float = settings.EMBED_QUERY_MAX_WAIT_SECONDS
    remaining: float | None = remaining_seconds()
    if remaining is not None:
        # Beklemeden sonra embedding çağrısının kendisine de süre kalmalı
        max_wait = min(max_wait, remaining - settings.EMBED_QUERY_TIMEOUT_SECONDS)

    started_at: float = time.monotonic()
    while True:
        with _lock:
            now: float = time.monotonic()
            log: list[tuple[float, int, int]] = [
                entry for entry in _usage_log.get(model_name, []) if now - entry[0] < WINDOW_SECONDS
            ]
            _usage_log[model_name] = log
            used_tokens: int = sum(entry[1] for entry in log)
            used_texts: int = sum(entry[2] for entry in log)

            admitted: int = 0
            for cost in token_costs:
                if used_tokens + cost > max_tokens or used_texts + 1 > max_texts:
                    break
                used_tokens += cost
                used_texts += 1
                admitted += 1

            if admitted > 0:
                batch_tokens: int = sum(token_costs[:admitted])
                log.append((now, batch_tokens, admitted))
                logger.info(
                    f"Embedding bütçesi [{model_name}, {'sorgu' if is_query else 'belge'}]: "
                    f"paket {admitted} metin / {batch_tokens} token; "
                    f"pencere {used_tokens}/{max_tokens} token, {used_texts}/{max_texts} metin"
                )
                return admitted

            if not log:
                raise ValueError(
                    f"Tek bir metin ({token_costs[0]} token) dakikalık bütçeye ({max_tokens}) sığmıyor."
                )
            wait_seconds: float = log[0][0] + WINDOW_SECONDS - now + 0.1

        if is_query and (time.monotonic() - started_at) + wait_seconds > max_wait:
            raise EmbeddingRateLimitError("Embedding bütçesi dolu, sorgu için bekleme süresi aşıldı.")
        logger.info(f"Embedding bütçesi dolu [{model_name}], {wait_seconds:.1f} sn bekleniyor")
        time.sleep(wait_seconds)
