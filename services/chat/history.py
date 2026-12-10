"""Kayıtlı sohbetlerin listesi, mesaj geçmişi ve silinmesi."""
import json

from core.config import settings
from core.errors import NotFoundError
from db.chats import delete_chat_record, get_chat, get_recent_messages, list_chats
from models.schemas import ChatHistoryMessage, ChatHistoryResponse, ChatListItem
from services.chat.quote_check import add_not_found_text, get_web_notice


def get_chat_list(session_id: str) -> list[ChatListItem]:
    """Oturumun geçmiş sohbetlerini (başlık = ilk soru) en yeni üstte döndürür."""
    return [
        ChatListItem(
            chat_id=chat["chat_id"],
            title=chat["title"] or "",
            doc_ids=json.loads(chat["doc_ids_json"]),
            mode=chat["mode"],
            updated_at=chat["updated_at"],
            message_count=chat["message_count"],
        )
        for chat in list_chats(session_id, settings.CHAT_LIST_LIMIT)
    ]


def get_chat_history(chat_id: str, session_id: str, language: str) -> ChatHistoryResponse:
    """
    Bir sohbetin kayıtlı mesajlarını, asistan cevaplarının durumu, açıklaması ve kanıtlarıyla döndürür.
    "Bulunamadı" kayıtlarına sabit metin language dilinde eklenir. Kanıtlardaki chunk metni şemada olmadığı için
    kullanıcıya gitmez. Sohbet yoksa ya da başka oturumunsa NotFoundError.
    """
    chat: dict | None = get_chat(chat_id, session_id)
    if chat is None:
        raise NotFoundError("chat_not_found")

    return ChatHistoryResponse(
        chat_id=chat_id,
        doc_ids=json.loads(chat["doc_ids_json"]),
        mode=chat["mode"],
        messages=[
            ChatHistoryMessage(
                role=message["role"],
                content=add_not_found_text(
                    message["references"].get("status"), message["content"],
                    message["references"].get("explanation", ""), language,
                ),
                status=message["references"].get("status"),
                explanation=message["references"].get("explanation", ""),
                evidence=message["references"].get("evidence", []),
                web_answer=message["references"].get("web_answer", ""),
                web_evidence=message["references"].get("web_evidence", []),
                web_notice=get_web_notice(message["references"].get("web_status"), language),
            )
            for message in get_recent_messages(chat_id, settings.CHAT_HISTORY_MAX_MESSAGES)
        ],
    )


def delete_chat(chat_id: str, session_id: str) -> None:
    """Oturumun sohbetini mesajlarıyla siler; yoksa ya da başka oturumunsa NotFoundError."""
    if not delete_chat_record(chat_id, session_id):
        raise NotFoundError("chat_not_found")
