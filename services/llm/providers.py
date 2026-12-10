"""
Groq ve Gemini adaptörleri. Her biri tek bir model denemesi yapar (SDK tekrarları kapalı) ve kütüphane
hatalarını ModelCallError'a çevirir; sıradaki adıma zincir karar verir.
"""
import os
import re
from typing import NamedTuple

import groq
import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel

from core.config import settings
from core.errors import FailureReason, ModelCallError, ServiceBusyError, UpstreamError

_groq_client = groq.Groq(api_key=settings.GROQ_API_KEY, max_retries=0)
_gemini_client = genai.Client(
    api_key=settings.GEMINI_API_KEY,
    http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
)
# Groq 429 mesajında günlük sınırın adı ("tokens per day (TPD)"); dakikalık sınırda bunlar geçmez
_GROQ_DAILY_LIMIT = re.compile(r"per day|\b[TR]PD\b", re.IGNORECASE)


class ModelReply(NamedTuple):
    """Modelin cevabı. problem doluysa cevap kullanılamaz (yarıda kesilmiş, engellenmiş ya da boş)."""

    text: str
    input_tokens: int
    output_tokens: int  # düşünme tokenları dahil
    problem: str | None = None
    thinking_tokens: int | None = None  # sağlayıcı ayrıca bildirmediyse None


def request_model(
    model: str,
    messages: list[dict],
    response_model: type[BaseModel],
    max_completion_tokens: int,
    temperature: float,
    thinking: str,
    timeout_seconds: int,
    thinking_allowance_tokens: int,
) -> ModelReply:
    """
    Mesajları verilen modele, response_model'in JSON şemasıyla gönderir ve ham cevabı döndürür. Gemini'de cevap
    sınırına thinking_allowance_tokens eklenir (düşünme tokenları sınırdan düşer). İstek başarısız olursa
    ModelCallError fırlatır.
    """
    if settings.LLM_MODELS[model]["provider"] == "groq":
        return _request_groq(
            model, messages, response_model, max_completion_tokens, temperature, thinking, timeout_seconds
        )
    return _request_gemini(
        model, messages, response_model, max_completion_tokens, thinking, timeout_seconds, thinking_allowance_tokens
    )


def _request_groq(
    model: str,
    messages: list[dict],
    response_model: type[BaseModel],
    max_completion_tokens: int,
    temperature: float,
    thinking: str,
    timeout_seconds: int,
) -> ModelReply:
    """Groq'a strict JSON şemasıyla tek istek gönderir."""
    try:
        response = _groq_client.with_options(timeout=timeout_seconds).chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature,
            max_completion_tokens=max_completion_tokens,
            reasoning_effort=thinking,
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
    except (groq.APIError, httpx.HTTPError) as error:
        raise ModelCallError(_classify_groq_error(error), _describe_groq_error(error)) from error

    choice = response.choices[0]
    problem: str | None = None
    if choice.finish_reason == "length":
        problem = f"cevap {max_completion_tokens} token sınırında yarıda kesildi"
    elif not choice.message.content:
        problem = f"boş cevap (finish_reason={choice.finish_reason})"
    return ModelReply(
        choice.message.content or "", response.usage.prompt_tokens, response.usage.completion_tokens, problem
    )


def transcribe_audio(audio_path: str, language: str | None, timeout_seconds: float) -> list[dict]:
    """
    Ses dosyasını Groq Whisper ile yazıya çevirir ve segmentleri ({"start", "end", "text", "no_speech_prob",
    "avg_logprob", "compression_ratio"}) döndürür. Yedek model yoktur: 429 ServiceBusyError, diğer hatalar
    UpstreamError olur. language boşsa Whisper dili kendisi algılar.
    """
    try:
        with open(audio_path, "rb") as audio_file:
            response = _groq_client.with_options(timeout=timeout_seconds).audio.transcriptions.create(
                model=settings.MODEL_WHISPER,
                file=(os.path.basename(audio_path), audio_file),
                response_format="verbose_json",
                timestamp_granularities=["segment"],
                temperature=0.0,
                **({"language": language} if language else {}),
            )
    except (groq.APIError, httpx.HTTPError) as error:
        if _classify_groq_error(error) in (FailureReason.MINUTE_LIMIT, FailureReason.DAILY_LIMIT):
            raise ServiceBusyError(_describe_groq_error(error)) from error
        raise UpstreamError(_describe_groq_error(error)) from error
    segments = getattr(response, "segments", None)
    if segments is None:
        raise UpstreamError("Groq Whisper: cevapta segment yok")
    return [dict(segment) if isinstance(segment, dict) else segment.__dict__ for segment in segments]


def _classify_groq_error(error: Exception) -> FailureReason:
    """Groq/httpx hatasını başarısızlık nedenine çevirir."""
    # APITimeoutError, APIConnectionError'ın alt sınıfıdır: zaman aşımı sağlayıcının tamamını kapatmamalı.
    # Yalnızca bağlantının hiç kurulamadığı durumlar sağlayıcıya aittir
    if isinstance(error, groq.APIConnectionError):
        if isinstance(error.__cause__, (httpx.ConnectError, httpx.ConnectTimeout)):
            return FailureReason.UNREACHABLE
        return FailureReason.OVERLOADED
    if isinstance(error, groq.RateLimitError):
        return FailureReason.DAILY_LIMIT if _GROQ_DAILY_LIMIT.search(str(error)) else FailureReason.MINUTE_LIMIT
    if isinstance(error, groq.APIStatusError):
        # 498: Groq'un kapasite dolu kodu
        if error.status_code >= 500 or error.status_code == 498:
            return FailureReason.OVERLOADED
        return FailureReason.REJECTED
    if isinstance(error, httpx.HTTPError):
        return FailureReason.OVERLOADED
    return FailureReason.REJECTED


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


def _request_gemini(
    model: str,
    messages: list[dict],
    response_model: type[BaseModel],
    max_completion_tokens: int,
    thinking: str,
    timeout_seconds: int,
    thinking_allowance_tokens: int,
) -> ModelReply:
    """
    Gemini'ye JSON şemasıyla tek istek gönderir. Sıcaklık gönderilmez: Google, Gemini 3.x modellerinde
    varsayılanın değiştirilmemesini istiyor.
    """
    try:
        response = _gemini_client.models.generate_content(
            model=model,
            contents="\n\n".join(m["content"] for m in messages if m["role"] != "system"),
            config=types.GenerateContentConfig(
                system_instruction="\n\n".join(m["content"] for m in messages if m["role"] == "system") or None,
                max_output_tokens=max_completion_tokens + thinking_allowance_tokens,
                response_mime_type="application/json",
                response_json_schema=response_model.model_json_schema(),
                thinking_config=types.ThinkingConfig(thinking_level=thinking),
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                http_options=types.HttpOptions(timeout=timeout_seconds * 1000),  # milisaniye
            ),
        )
    except genai_errors.APIError as error:
        raise ModelCallError(_classify_gemini_error(error), f"Gemini: {error!r}") from error
    except (httpx.ConnectError, httpx.ConnectTimeout) as error:
        raise ModelCallError(FailureReason.UNREACHABLE, f"Gemini: {error!r}") from error
    except httpx.HTTPError as error:
        raise ModelCallError(FailureReason.OVERLOADED, f"Gemini: {error!r}") from error
    except genai_errors.UnknownApiResponseError as error:
        raise ModelCallError(FailureReason.BAD_OUTPUT, f"Gemini: {type(error).__name__}") from None

    finish_reason = response.candidates[0].finish_reason if response.candidates else None
    text: str = response.text or ""
    problem: str | None = None
    if finish_reason != types.FinishReason.STOP or not text:
        problem = f"cevap tamamlanmadı (finish_reason={getattr(finish_reason, 'value', finish_reason)})"
    usage = response.usage_metadata
    return ModelReply(
        text,
        (usage and usage.prompt_token_count) or 0,
        ((usage and usage.candidates_token_count) or 0) + ((usage and usage.thoughts_token_count) or 0),
        problem,
        usage.thoughts_token_count if usage else None,
    )


def _classify_gemini_error(error: genai_errors.APIError) -> FailureReason:
    """Gemini HTTP hatasını başarısızlık nedenine çevirir; günlük 429'da quotaId içinde "PerDay" geçer."""
    if error.code == 429:
        return FailureReason.DAILY_LIMIT if "PerDay" in str(error) else FailureReason.MINUTE_LIMIT
    # 408/499: istek zaman aşımında kesildi
    if error.code >= 500 or error.code in (408, 499):
        return FailureReason.OVERLOADED
    return FailureReason.REJECTED
