"""Sohbet isteğinin mesajları: kaynak chunk'ları, soru ve hafıza, istek bütçesine sığdırılarak."""
import logging

from agents.prompts import format_chat_memory, format_retrieved_chunks
from core.config import settings
from services.llm.budget import count_prompt_tokens

logger = logging.getLogger(__name__)


def build_chat_messages(
    system_prompt: str, context: str, user_message: str, memory: str = "", fixed_block: str = ""
) -> list[dict]:
    """
    System prompt, kaynak chunk bağlamı, kullanıcı sorusu, (varsa) sohbet hafızası ve (varsa) sabit blok (hukuk
    sohbetinde analizin kısa hali) alır; rol etiketli messages listesini döndürür. Sabit blok en başa, hafıza kaynak
    chunk'ların önüne konur.
    """
    user_content: str = f"SOURCE CHUNKS:\n{context}\n\nQUESTION:\n{user_message}"
    if memory:
        user_content = f"{memory}\n\n{user_content}"
    if fixed_block:
        user_content = f"{fixed_block}\n\n{user_content}"

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]


def fit_chat_prompt(
    system_prompt: str,
    chunks: list[dict],
    documents: list[dict],
    question: str,
    history: list[dict],
    summary_block: str = "",
    *,
    provider: str,
    extra_chunks: list[dict] | None = None,
    fixed_block: str = "",
) -> tuple[list[dict], list[dict]]:
    """
    Sohbet isteğini provider'ın ("gemini" / "groq") bütçesine sığdırarak kurar. Önce belge chunk'ları
    sağlayıcının chunk sınırına (RAG_CHAT_MAX_CHUNKS) indirilir; extra_chunks (web parçaları) bu sınıra sayılmaz
    ve belge chunk'larının arkasına eklenir. Giriş bütçesi (RAG_CHAT_MAX_INPUT_TOKENS) aşılırsa sırayla: hafızadaki
    mesajlar en eskiden atılır (son CHAT_MEMORY_MIN_MESSAGES kalır), kalanlar kısaltılır, eski konuşma
    özeti (summary_block) atılır, en son en düşük sıradaki chunk atılır. fixed_block (hukuk sohbetinde analizin kısa
    hali) hiç kırpılmaz. Mesajları ve modele giden chunk'ları döndürür; alıntılar yalnızca bu chunk'larda doğrulanmalıdır.
    """
    chunks = chunks[:settings.RAG_CHAT_MAX_CHUNKS[provider]] + (extra_chunks or [])
    budget: int = settings.RAG_CHAT_MAX_INPUT_TOKENS[provider]
    message_chars: int = settings.CHAT_MEMORY_MESSAGE_MAX_CHARS
    original_size: tuple[int, int] = (len(history), len(chunks))
    trimmed: bool = False
    while True:
        memory: str = "\n\n".join(
            part for part in (summary_block, format_chat_memory(history, message_chars)) if part
        )
        messages: list[dict] = build_chat_messages(
            system_prompt, format_retrieved_chunks(chunks, documents), question, memory, fixed_block
        )
        tokens: int = count_prompt_tokens(messages)
        if tokens <= budget:
            break
        trimmed = True
        if len(history) > settings.CHAT_MEMORY_MIN_MESSAGES:
            history = history[1:]
        elif history and message_chars > settings.CHAT_MEMORY_SHORT_MESSAGE_CHARS:
            message_chars = settings.CHAT_MEMORY_SHORT_MESSAGE_CHARS
        elif summary_block:
            summary_block = ""
        elif len(chunks) > 1:
            chunks = chunks[:-1]
        else:
            logger.warning(f"Sohbet isteği kısaltılamıyor ({provider}): yaklaşık {tokens} giriş tokenı")
            break

    if trimmed:
        logger.info(
            f"Sohbet isteği bütçeye göre kısaltıldı ({provider}): hafıza {original_size[0]} -> {len(history)} mesaj "
            f"(en fazla {message_chars} karakter), chunk {original_size[1]} -> {len(chunks)}, yaklaşık {tokens} token"
        )
    return messages, chunks
