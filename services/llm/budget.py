"""Token sayımı: isteğin giriş boyutunun modele gitmeden önce tahmin edilmesi (tek tiktoken kodlaması)."""
import math

import tiktoken

from core.config import settings

_ENCODER = tiktoken.get_encoding("o200k_base")


def count_tokens(text: str) -> int:
    """Metnin o200k token sayısı."""
    # Belgedeki "<|...|>" gibi diziler özel token sayılmasın, düz metin olarak sayılsın
    return len(_ENCODER.encode(text, disallowed_special=()))


def count_prompt_tokens(messages: list[dict]) -> int:
    """Mesajların yaklaşık giriş tokenı: o200k sayımı ve üstüne LLM_TOKEN_ESTIMATE_MARGIN payı."""
    total: int = sum(count_tokens(message["content"]) for message in messages)
    return math.ceil(total * settings.LLM_TOKEN_ESTIMATE_MARGIN)
