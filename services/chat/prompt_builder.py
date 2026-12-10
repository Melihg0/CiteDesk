"""Sohbet isteğinin mesajları: kaynak chunk'ları, soru ve hafıza, istek bütçesine sığdırılarak."""
import logging

from agents.prompts import format_chat_memory, format_retrieved_chunks
from core.config import settings
from db.chunk_search import get_ordered_chunks
from services.llm.budget import count_prompt_tokens
from services.vector.retrieval import chunk_key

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


def select_document_chunks(provider: str, chunks: list[dict], documents: list[dict]) -> list[dict]:
    """
    Sağlayıcıya (provider) gidecek belge chunk'larını seçer. RAG_CHAT_FULL_TEXT_MAX_TOKENS[provider] doluysa ve seçili
    belgelerin metninin tamamı bu sınırın altındaysa belgelerin bütün chunk'ları (belge belge, sırasıyla) gider; değilse
    arama sonucunun ilk RAG_CHAT_MAX_CHUNKS[provider] chunk'ı. RAG_CHAT_NEIGHBOR_CHUNKS[provider] açıksa her chunk'ın
    belgedeki önceki ve sonraki chunk'ı da (bölünmüş cümle, tablo, slayt için) yanına eklenir. Chunk'lar kelime araması
    tablosundan okunur; belgenin satırları yoksa arama sonucu olduğu gibi kullanılır.
    """
    selected: list[dict] = chunks[:settings.RAG_CHAT_MAX_CHUNKS[provider]]
    full_text_limit: int = settings.RAG_CHAT_FULL_TEXT_MAX_TOKENS[provider]
    needs_stored: bool = bool(full_text_limit) or settings.RAG_CHAT_NEIGHBOR_CHUNKS[provider]
    stored: list[dict] = get_ordered_chunks([doc["doc_id"] for doc in documents]) if needs_stored and documents else []
    if full_text_limit and stored and {chunk["doc_id"] for chunk in stored} == {doc["doc_id"] for doc in documents}:
        tokens: int = count_prompt_tokens([{"content": chunk["text"]} for chunk in stored])
        if tokens <= full_text_limit:
            logger.info(f"Belgelerin tamamı gidiyor ({provider}): {len(stored)} chunk, yaklaşık {tokens} token")
            return stored
    if not settings.RAG_CHAT_NEIGHBOR_CHUNKS[provider] or not stored:
        return selected
    by_position: dict[tuple[str, int], dict] = {(chunk["doc_id"], chunk["chunk_index"]): chunk for chunk in stored}
    expanded: dict[tuple, dict] = {}
    for chunk in selected:
        index: int | None = chunk.get("chunk_index")
        around: list[tuple] = [] if index is None else [(chunk["doc_id"], index - 1), (chunk["doc_id"], index + 1)]
        before, after = ([by_position[key]] if key in by_position else [] for key in around) if around else ([], [])
        for item in [*before, chunk, *after]:
            expanded.setdefault(chunk_key(item), item)
    return list(expanded.values())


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
    sağlayıcıya göre seçilir (select_document_chunks; web parçaları varken yalnızca ilk WEB_DOC_CHUNKS[provider] chunk);
    extra_chunks (web parçaları, sağlayıcının parça uzunluğuyla) chunk sınırına sayılmaz ve belge chunk'larının arkasına eklenir. Giriş bütçesi (RAG_CHAT_MAX_INPUT_TOKENS) aşılırsa sırayla: hafızadaki
    mesajlar en eskiden atılır (son CHAT_MEMORY_MIN_MESSAGES kalır), kalanlar kısaltılır, eski konuşma
    özeti (summary_block) atılır, en son en düşük sıradaki chunk atılır. fixed_block (hukuk sohbetinde analizin kısa
    hali) hiç kırpılmaz. Mesajları ve modele giden chunk'ları döndürür; alıntılar yalnızca bu chunk'larda doğrulanmalıdır.
    """
    own_documents: list[dict] = [doc for doc in documents if not doc.get("url")]   # web sonuçları kullanıcının belgesi değil
    web_chunks: list[dict] = [
        {**chunk, "text": chunk["excerpts"][provider][0], "page_number": chunk["excerpts"][provider][1]}
        if provider in chunk.get("excerpts", {}) else chunk
        for chunk in extra_chunks or []
    ]
    chunks = (
        chunks[:settings.WEB_DOC_CHUNKS[provider]] if web_chunks
        else select_document_chunks(provider, chunks, own_documents)
    ) + web_chunks
    budget: int = settings.RAG_CHAT_MAX_INPUT_TOKENS[provider]
    message_chars: int = settings.RAG_CHAT_MEMORY_MESSAGE_MAX_CHARS[provider]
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
