"""
Model zinciri: sıradaki modeli dener, hata veren modeli bir süre atlar ve Gemini modellerinin istek
sınırlarını yerelde sayar. Soğuma ve dakikalık sayaç süreç belleğinde, günlük sayaç SQLite'tadır.
"""
import logging
import threading

from pydantic import BaseModel, ValidationError

from core import deadline
from core.config import settings
from core.errors import FailureReason, LLMChainUnavailableError, ModelCallError
from db.llm_usage import add_llm_usage, get_llm_usage
from services.embedding.quota import get_quota_date
from services.llm.budget import count_prompt_tokens
from services.llm.providers import request_model

logger = logging.getLogger(__name__)
_MINUTE_SECONDS: float = 60.0

# Sohbet istekleri ve arka plan yüklemesi aynı durumu farklı iş parçacıklarından kullanır
_lock = threading.Lock()
_cooling_until: dict[str, float] = {}                # model ya da sağlayıcı adı -> atlanacağı son an
_overload_streak: dict[str, int] = {}                # model -> arada cevap vermeden art arda yoğunluk hatası
_minute_log: dict[str, list[tuple[float, int]]] = {}  # model -> son dakikadaki istekler: (an, giriş tokenı)


def call_llm(
    chain_name: str,
    messages: list[dict],
    response_model: type[BaseModel],
    max_completion_tokens: int,
    temperature: float,
    timeout_seconds: int = settings.LLM_TIMEOUT_SECONDS,
) -> tuple[BaseModel, str]:
    """
    Mesajları zincirdeki modellere sırayla gönderir; response_model ile doğrulanan ilk cevabı ve cevabı
    veren modelin adını döndürür. Aynı model aynı istekte tekrar denenmez. Soğumadaki modeller atlanır;
    denenecek başka model yoksa soğumalar yok sayılıp bir tur daha bakılır (sayacı dolan model yine
    atlanır). Kalan süre bir denemeye yetmiyorsa ya da hiçbir model cevap vermezse LLMChainUnavailableError.
    """
    input_tokens: int = count_prompt_tokens(messages)
    attempted: bool = False
    for ignore_cooldowns in (False, True):
        for model, thinking in settings.LLM_CHAINS[chain_name]:
            if not ignore_cooldowns and _is_cooling(model):
                continue
            remaining: float | None = deadline.remaining_seconds()
            if remaining is not None and remaining < timeout_seconds:
                raise LLMChainUnavailableError(
                    f"{chain_name}: süre bütçesi yetmiyor ({remaining:.0f} sn kaldı, {timeout_seconds} sn gerekli)."
                )
            if not _reserve_request(model, input_tokens):
                continue
            attempted = True
            started: float = deadline.now()
            try:
                result: BaseModel = _try_model(
                    chain_name, model, thinking, messages, response_model, max_completion_tokens,
                    temperature, timeout_seconds,
                )
            except ModelCallError as error:
                _record_failure(model, error.reason)
                logger.warning(f"LLM [{model}] başarısız ({error.reason}, {deadline.now() - started:.1f} sn): {error}")
                continue
            return result, model
        if attempted:
            break
    raise LLMChainUnavailableError(f"{chain_name}: zincirdeki hiçbir model cevap veremedi.")


def _try_model(
    chain_name: str,
    model: str,
    thinking: str,
    messages: list[dict],
    response_model: type[BaseModel],
    max_completion_tokens: int,
    temperature: float,
    timeout_seconds: int,
) -> BaseModel:
    """Tek modele istek gönderir ve cevabı doğrular; kullanılamayan cevap ModelCallError(BAD_OUTPUT) olur."""
    started: float = deadline.now()
    reply = request_model(
        model, messages, response_model, max_completion_tokens, temperature, thinking, timeout_seconds
    )
    _record_reply(model)
    thinking_tokens: int | str = "-" if reply.thinking_tokens is None else reply.thinking_tokens
    logger.info(
        f"LLM [{model}] ({chain_name}) token: giriş={reply.input_tokens}, çıkış={reply.output_tokens}, "
        f"düşünme={thinking_tokens} · süre={deadline.now() - started:.1f} sn"
    )
    if reply.problem:
        raise ModelCallError(FailureReason.BAD_OUTPUT, reply.problem)
    try:
        return response_model.model_validate_json(reply.text)
    except ValidationError as error:
        # Model çıktısı belge metni içerebilir: log'a yalnızca hata türleri ve alan adları yazılır
        problems = [(item["type"], item["loc"]) for item in error.errors(include_input=False, include_url=False)]
        raise ModelCallError(FailureReason.BAD_OUTPUT, f"cevap şemaya uymuyor {problems}") from None


def _is_cooling(model: str) -> bool:
    """Model ya da sağlayıcısı şu an atlanıyor mu."""
    provider: str = settings.LLM_MODELS[model]["provider"]
    with _lock:
        now: float = deadline.now()
        return any(_cooling_until.get(key, 0.0) > now for key in (model, provider))


def _reserve_request(model: str, input_tokens: int) -> bool:
    """
    Sayaç tutulan modelde isteği dakikalık ve günlük sayaca yazar (başarısız olacak denemeler dahil).
    Sınır doluysa hiçbir şey yazmadan False döner: istek gönderilmez.
    """
    limits: dict = settings.LLM_MODELS[model]
    if "requests_per_day" not in limits:
        return True

    with _lock:
        usage_date: str = get_quota_date()
        if get_llm_usage(model, usage_date) >= limits["requests_per_day"]:
            logger.info(f"LLM [{model}] günlük istek sayacı dolu, atlanıyor")
            return False
        now: float = deadline.now()
        window: list[tuple[float, int]] = [
            entry for entry in _minute_log.get(model, []) if now - entry[0] < _MINUTE_SECONDS
        ]
        _minute_log[model] = window
        if (
            len(window) >= limits["requests_per_minute"]
            or sum(tokens for _, tokens in window) + input_tokens > limits["tokens_per_minute"]
        ):
            logger.info(f"LLM [{model}] dakikalık sayaç dolu, atlanıyor")
            return False
        window.append((now, input_tokens))
        add_llm_usage(model, usage_date)
    return True


def _record_reply(model: str) -> None:
    """Model cevap verdi: art arda hata sayısı ve soğuması sıfırlanır."""
    with _lock:
        _overload_streak.pop(model, None)
        _cooling_until.pop(model, None)


def _record_failure(model: str, reason: FailureReason) -> None:
    """Başarısızlık nedenine göre modeli ya da sağlayıcısını bir süre atlanacak diye işaretler."""
    with _lock:
        key: str = model
        seconds: int = settings.LLM_COOLDOWN_SECONDS
        if reason == FailureReason.OVERLOADED:
            _overload_streak[model] = _overload_streak.get(model, 0) + 1
            if _overload_streak[model] >= settings.LLM_OVERLOAD_STREAK_LIMIT:
                seconds = settings.LLM_LONG_COOLDOWN_SECONDS
        elif reason == FailureReason.UNREACHABLE:
            key = settings.LLM_MODELS[model]["provider"]
        elif reason == FailureReason.DAILY_LIMIT:
            seconds = settings.LLM_LONG_COOLDOWN_SECONDS
        elif reason != FailureReason.MINUTE_LIMIT:
            return  # reddedilen istek ve kullanılamayan cevap modeli soğutmaz
        _cooling_until[key] = max(_cooling_until.get(key, 0.0), deadline.now() + seconds)


def reset_chain_state() -> None:
    """Bellekteki soğuma, hata dizisi ve dakikalık sayaçları sıfırlar (testler için)."""
    with _lock:
        _cooling_until.clear()
        _overload_streak.clear()
        _minute_log.clear()
