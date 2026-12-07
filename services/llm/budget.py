"""İsteğin giriş boyutunun modele gitmeden önce tahmin edilmesi."""
import math

import tiktoken

from core.config import settings

_ENCODER = tiktoken.get_encoding("o200k_base")


def count_prompt_tokens(messages: list[dict]) -> int:
    """Mesajların yaklaşık giriş tokenı: o200k sayımı ve üstüne LLM_TOKEN_ESTIMATE_MARGIN payı."""
    # Belgedeki "<|...|>" gibi diziler özel token sayılmasın, düz metin olarak sayılsın
    total: int = sum(len(_ENCODER.encode(message["content"], disallowed_special=())) for message in messages)
    return math.ceil(total * settings.LLM_TOKEN_ESTIMATE_MARGIN)
