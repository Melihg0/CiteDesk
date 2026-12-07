import logging
import time

import groq
import httpx
from pydantic import BaseModel, ValidationError
from tenacity import retry, retry_if_exception_type, stop_after_attempt

from core.config import settings
from core.deadline import remaining_seconds, require_time
from core.errors import LLMInvalidOutputError, LLMOutputTruncatedError, ServiceBusyError, UpstreamError

logger = logging.getLogger(__name__)
groq_client = groq.Groq(api_key=settings.GROQ_API_KEY)


def build_chat_messages(system_prompt: str, context: str, user_message: str, memory: str = "") -> list[dict]:
    """
    System prompt, kaynak chunk bağlami, kullanici sorusu ve (varsa) sohbet hafizasini alir;
    Groq'un beklediği rol etiketli messages listesini döndürür. Hafiza kaynak chunk'larin önüne konur.
    """
    user_content: str = f"SOURCE CHUNKS:\n{context}\n\nQUESTION:\n{user_message}"
    if memory:
        user_content = f"{memory}\n\n{user_content}"

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]


def _retry_wait_seconds(error: groq.APIError) -> float | None:
    """
    Hata sonrası bir kez daha denemeden önce beklenecek süre; denenmeyecekse None. 429'da yalnızca
    kısa Retry-After için, 5xx ve bağlantı hatasında kısa bir beklemeyle denenir; zaman aşımı denenmez.
    """
    if isinstance(error, groq.RateLimitError):
        try:
            wait = float(error.response.headers.get("retry-after", ""))
        except ValueError:
            return None
        return wait if 0 <= wait <= settings.LLM_RETRY_MAX_WAIT_SECONDS else None
    if isinstance(error, groq.APITimeoutError):
        return None
    if isinstance(error, (groq.InternalServerError, groq.APIConnectionError)):
        return settings.LLM_SERVER_ERROR_RETRY_WAIT_SECONDS
    return None


def _create_completion(**request: object) -> object:
    """
    Groq isteğini gönderir. Süre bütçesi olmayan (arka plan) işte SDK'nın kendi zaman aşımı ve tekrarları
    geçerlidir. Kullanıcının beklediği istekte SDK tekrarları kapalıdır: deneme başına kısa zaman aşımı
    kullanılır ve yalnızca süre yetiyorsa bir kez daha denenir.
    """
    if remaining_seconds() is None:
        return groq_client.chat.completions.create(**request)

    require_time(settings.LLM_TIMEOUT_SECONDS)
    client = groq_client.with_options(max_retries=0, timeout=settings.LLM_TIMEOUT_SECONDS)
    try:
        return client.chat.completions.create(**request)
    except groq.APIError as error:
        wait: float | None = _retry_wait_seconds(error)
        if wait is None or remaining_seconds() < wait + settings.LLM_TIMEOUT_SECONDS:
            raise
        logger.warning(f"Groq isteği {wait:.1f} sn sonra bir kez daha denenecek: {type(error).__name__}")
        time.sleep(wait)
        return client.chat.completions.create(**request)


def _describe_groq_error(error: Exception) -> str:
    """
    Groq hatasının log metni: hata türü, HTTP durumu, sağlayıcının hata kodu ve mesajı. Cevap gövdesinin
    geri kalanı yazılmaz; yarım model çıktısı (failed_generation) belge metni içerebilir.
    """
    body: object = getattr(error, "body", None)
    detail: object = body.get("error") if isinstance(body, dict) else None
    status: object = getattr(error, "status_code", "-")
    if not isinstance(detail, dict):
        return f"Groq: {type(error).__name__} (HTTP {status})"
    return f"Groq: {type(error).__name__} (HTTP {status}, {detail.get('code')}): {detail.get('message')}"


@retry(
    retry=retry_if_exception_type(LLMInvalidOutputError),
    stop=stop_after_attempt(settings.LLM_SCHEMA_RETRY_ATTEMPTS),
    reraise=True,
)
def call_groq(
    messages: list[dict],
    model: str,
    response_model: type[BaseModel],
    max_completion_tokens: int,
    temperature: float,
) -> BaseModel:
    """
    Messages listesini Groq'a strict JSON şemasiyla gönderir, cevabi
    response_model ile doğrular ve doğrulanmiş Pydantic nesnesini döndürür.
    Cevap yarida kesilirse LLMOutputTruncatedError firlatir (tekrar denenmez);
    şema doğrulama hatasında tenacity bir kez daha dener, yine olmazsa LLMInvalidOutputError.
    Groq hataları uygulama hatasına çevrilir: kota/yoğunluk ServiceBusyError, diğerleri UpstreamError.
    """
    try:
        response = _create_completion(
            model=model,
            messages=messages,
            temperature=temperature,
            max_completion_tokens=max_completion_tokens,
            reasoning_effort=settings.RAG_CHAT_REASONING_EFFORT,
            include_reasoning=False,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": response_model.__name__,
                    "schema": response_model.model_json_schema(),
                    "strict": True,
                },
            },
        )
    except groq.RateLimitError as error:
        raise ServiceBusyError(_describe_groq_error(error)) from error
    except (groq.APIError, httpx.HTTPError) as error:
        raise UpstreamError(_describe_groq_error(error)) from error

    logger.info(
        f"Groq [{model}] token: giriş={response.usage.prompt_tokens}, "
        f"çıkış={response.usage.completion_tokens}"
    )

    choice = response.choices[0]
    if choice.finish_reason == "length":
        raise LLMOutputTruncatedError(
            f"Model cevabı {max_completion_tokens} token sinirinda yarida kesildi."
        )

    try:
        return response_model.model_validate_json(choice.message.content)
    except ValidationError as error:
        # Model çıktısı belge metni içerebilir: log'a yalnızca hata türleri ve alan adları yazılır
        problems = [(item["type"], item["loc"]) for item in error.errors(include_input=False, include_url=False)]
        raise LLMInvalidOutputError(f"Groq: cevap şemaya uymuyor {problems}") from None
