"""Kayıtlı sohbetlerin listesi ve mesaj geçmişi."""
import json

from core.config import settings
from core.errors import NotFoundError
from db.chats import get_chat, get_recent_messages, list_chats
from models.schemas import ChatHistoryMessage, ChatHistoryResponse, ChatListItem


def get_chat_list() -> list[ChatListItem]:
    """Geçmiş sohbetleri (başlık = ilk soru) en yeni üstte döndürür."""
    return [
        ChatListItem(
            chat_id=chat["chat_id"],
            title=chat["title"] or "",
            doc_ids=json.loads(chat["doc_ids_json"]),
            updated_at=chat["updated_at"],
            message_count=chat["message_count"],
        )
        for chat in list_chats(settings.CHAT_LIST_LIMIT)
    ]


def get_chat_history(chat_id: str) -> ChatHistoryResponse:
    """
    Bir sohbetin kayıtlı mesajlarını, asistan cevaplarının durumu, açıklaması ve kanıtlarıyla döndürür.
    Kanıtlardaki chunk metni şemada olmadığı için kullanıcıya gitmez. Sohbet yoksa NotFoundError.
    """
    chat: dict | None = get_chat(chat_id)
    if chat is None:
        raise NotFoundError("chat_not_found")

    return ChatHistoryResponse(
        chat_id=chat_id,
        doc_ids=json.loads(chat["doc_ids_json"]),
        messages=[
            ChatHistoryMessage(
                role=message["role"],
                content=message["content"],
                status=message["references"].get("status"),
                explanation=message["references"].get("explanation", ""),
                evidence=message["references"].get("evidence", []),
            )
            for message in get_recent_messages(chat_id, settings.CHAT_HISTORY_MAX_MESSAGES)
        ],
    )
