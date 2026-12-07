import logging

import groq
import httpx
from pydantic import BaseModel, ValidationError
from tenacity import retry, retry_if_exception_type, stop_after_attempt

from core.config import settings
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
    şema doğrulama hatasinda tenacity bir kez daha dener, yine olmazsa LLMInvalidOutputError.
    Groq hatalari uygulama hatasina çevrilir: kota/yoğunluk ServiceBusyError, digerleri UpstreamError.
    """
    try:
        response = groq_client.chat.completions.create(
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
        raise ServiceBusyError(f"Groq: {error!r}") from error
    except (groq.APIError, httpx.HTTPError) as error:
        raise UpstreamError(f"Groq: {error!r}") from error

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
        raise LLMInvalidOutputError(f"Groq: {error!r}") from error
