from fastapi import APIRouter, Depends

from models.schemas import LegalAnalysisRequest, LegalAnalysisResponse, LegalAnalysisStarted
from routers.session_router import get_client_ip, get_session_id, get_ui_language
from services.legal.analysis import get_analysis_view, start_analysis, validate_analysis_request

router = APIRouter(prefix="/api/legal", tags=["Legal"])


@router.post("/analyses", status_code=202, response_model=LegalAnalysisStarted)
def start_analysis_endpoint(
    request: LegalAnalysisRequest,
    session_id: str = Depends(get_session_id),
    client_ip: str = Depends(get_client_ip),
    language: str = Depends(get_ui_language),
) -> dict:
    """
    Belgenin hukuk analizini başlatır: bir hukuk sohbeti açar ve analizi arka plana verir (bir analiz hakkı harcar; soru
    hakkından düşmez). Belgenin oturumda hazır ya da işlenen analizi varsa yenisi başlatılmaz, o döner (already_exists).
    Belge yoksa 404, PDF ya da web sayfası değilse 400, hazır değilse 409, sıra doluysa ya da analiz hakkı bittiyse 429.
    """
    document: dict = validate_analysis_request(request.doc_id, session_id)
    return start_analysis(document, session_id, client_ip, request.language or language)


@router.get("/analyses/{chat_id}", response_model=LegalAnalysisResponse)
def get_analysis_endpoint(
    chat_id: str, session_id: str = Depends(get_session_id), language: str = Depends(get_ui_language)
) -> dict:
    """Hukuk sohbetinin analizini durumuyla döndürür; arayüz bitene kadar belli aralıklarla sorar. Yoksa 404."""
    return get_analysis_view(chat_id, session_id, language)
