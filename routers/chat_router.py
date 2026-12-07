from fastapi import APIRouter

from models.schemas import ChatHistoryResponse, ChatListItem, ChatRequest, ChatResponse
from services.chat.flow import answer_chat, validate_chat_request
from services.chat.history import get_chat_history, get_chat_list

router = APIRouter(prefix="/api/chat", tags=["Chat"])


@router.get("", response_model=list[ChatListItem])
def list_chats_endpoint() -> list[ChatListItem]:
    """Geçmiş sohbetleri en yeni üstte döndürür. Modele gidilmez."""
    return get_chat_list()


@router.get("/{chat_id}", response_model=ChatHistoryResponse)
def get_chat_history_endpoint(chat_id: str) -> ChatHistoryResponse:
    """Bir sohbetin kayıtlı mesajlarını döndürür. Sohbet yoksa 404."""
    return get_chat_history(chat_id)


@router.post("", response_model=ChatResponse)
def chat_endpoint(request: ChatRequest) -> ChatResponse:
    """Seçilen belgelere sorulan soruyu kaynak göstererek cevaplar."""
    return answer_chat(request, validate_chat_request(request))
