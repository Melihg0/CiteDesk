from fastapi import APIRouter, Depends

from core.config import settings
from core.deadline import request_budget
from models.schemas import ChatHistoryResponse, ChatListItem, ChatRequest, ChatResponse
from routers.session_router import get_client_ip, get_session_id, get_started_at, get_ui_language
from services.chat.flow import answer_chat, validate_chat_request
from services.chat.history import delete_chat, get_chat_history, get_chat_list
from services.session.limits import count_question

router = APIRouter(prefix="/api/chat", tags=["Chat"])


@router.get("", response_model=list[ChatListItem])
def list_chats_endpoint(session_id: str = Depends(get_session_id)) -> list[ChatListItem]:
    """Oturumun geçmiş sohbetlerini en yeni üstte döndürür. Modele gidilmez."""
    return get_chat_list(session_id)


@router.get("/{chat_id}", response_model=ChatHistoryResponse)
def get_chat_history_endpoint(
    chat_id: str, session_id: str = Depends(get_session_id), language: str = Depends(get_ui_language)
) -> ChatHistoryResponse:
    """Bir sohbetin kayıtlı mesajlarını döndürür. Sohbet yoksa ya da başkasınınsa 404."""
    return get_chat_history(chat_id, session_id, language)


@router.delete("/{chat_id}", status_code=204)
def delete_chat_endpoint(chat_id: str, session_id: str = Depends(get_session_id)) -> None:
    """Sohbeti mesajlarıyla siler. Sohbet yoksa ya da başkasınınsa 404."""
    delete_chat(chat_id, session_id)


@router.post("", response_model=ChatResponse)
def chat_endpoint(
    request: ChatRequest,
    session_id: str = Depends(get_session_id),
    client_ip: str = Depends(get_client_ip),
    started_at: float = Depends(get_started_at),
    language: str = Depends(get_ui_language),
) -> ChatResponse:
    """Seçilen belgelere sorulan soruyu kaynak göstererek cevaplar."""
    documents: list[dict] = validate_chat_request(request, session_id)
    count_question(session_id, client_ip)
    with request_budget(settings.CHAT_TIME_BUDGET_SECONDS, started_at):
        return answer_chat(request, session_id, documents, language)
