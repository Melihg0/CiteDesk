# DOSYA YOLU: models/schemas.py
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatRequest(BaseModel):
    doc_ids: list[str] = Field(
        ...,
        min_length=1,
        description="Sohbete dahil edilen kaynaklarin (PDF, YouTube, Web) doc_id listesi."
    )
    message: str
    chat_id: Optional[str] = None  # Devam eden sohbetin kimliği; boşsa yeni sohbet açılır
    mode: Literal["general", "legal"] = "general"
    use_web: bool = False  # Açıksa soru, gerekirse web aramasıyla da cevaplanır (soru metni arama sağlayıcısına gider)
    # Arayüz düğmesinin açık eylemi: "simplify" sohbetin son cevabını daha basit anlatır (arama yapılmaz)
    action: Optional[Literal["simplify"]] = None


class ModelAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Alan sırası önemli: model JSON'u yukarıdan aşağı yazar; önce alıntıyı bulur, cevabı ona dayandırır.
    evidence: list[str] = Field(
        ...,
        description="Verbatim quotes copied character for character from SOURCE CHUNKS. "
        "At most 3. Empty list if nothing is related."
    )
    document_answer: str = Field(
        ...,
        description="Answer based only on evidence, in the requested language. Empty string if evidence is empty."
    )
    explanation: str = Field(
        ...,
        description="Optional general knowledge that is not in the documents, in the requested language. "
        "Empty string if not needed."
    )


class WebModelAnswer(BaseModel):
    """Web arama sonuçları da bağlama girdiğinde cevap şeması; web kullanılmıyorsa ModelAnswer kullanılır."""

    model_config = ConfigDict(extra="forbid")

    # Alan sırası önemli: belge alanları önce, web alanları sonra yazılır; explanation en sonda kalır.
    evidence: list[str] = Field(
        ...,
        description="Verbatim quotes copied character for character from SOURCE CHUNKS that are not marked [WEB]. "
        "At most 3. Empty list if nothing is related."
    )
    document_answer: str = Field(
        ...,
        description="Answer based only on evidence, in the requested language. Empty string if evidence is empty."
    )
    web_evidence: list[str] = Field(
        ...,
        description="Verbatim quotes copied character for character from SOURCE CHUNKS marked [WEB]. "
        "At most 2. Empty list if no web chunk helps."
    )
    web_answer: str = Field(
        ...,
        description="Answer based only on web_evidence, in the requested language. Empty string if web_evidence is empty."
    )
    explanation: str = Field(
        ...,
        description="Optional general knowledge that is not in the documents, in the requested language. "
        "Empty string if not needed."
    )


class SimplifiedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_answer: str = Field(
        ...,
        description="The previous document-based answer said again in plain words, in the same language."
    )
    explanation: str = Field(
        ...,
        description="Optional general knowledge that is not in the documents, in the same language. "
        "Empty string if not needed."
    )

    @field_validator("document_answer")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        """Boş sadeleştirme kullanılamaz: zincir sıradaki modele geçer. JSON şemasını değiştirmez."""
        if not value.strip():
            raise ValueError("document_answer boş")
        return value


class BasicQuestionRoute(BaseModel):
    """Web araması kapalıyken küçük modelin cevabı (web_query alanı yok)."""

    model_config = ConfigDict(extra="forbid")

    intent: Literal["new_question", "follow_up", "simplify", "document_overview"] = Field(
        ...,
        description="Type of the new message: new_question, follow_up, simplify or document_overview."
    )
    search_query: str = Field(
        ...,
        description="The new message rewritten as one self-contained question or phrase, in its own language."
    )
    language: str = Field(
        ...,
        description="English name of the language of the new message, for example Turkish or English."
    )


class QuestionRoute(BasicQuestionRoute):
    """Soru çözümleme sonucu. Web araması açıkken küçük model bu şemayla cevap verir; kapalıyken web_query boş kalır."""

    # Alan sırası önemli: web kararı, soru türü ve yeniden yazılmış sorudan sonra verilir
    web_query: str = Field(
        ...,
        description="Short web search query when the question needs a web search, otherwise an empty string."
    )


class DocumentSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Alan sırası önemli: model önce dili belirler, sonra özeti o dilde yazar.
    language: str = Field(
        ...,
        description="English name of the language of the excerpts, for example Turkish or English."
    )
    summary: str = Field(
        ...,
        description="One paragraph overview in that language, 80 to 120 words."
    )


class ChatSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(
        ...,
        description="Updated running summary of the conversation, in English, one paragraph of 120 to 150 words."
    )


class SummaryTranslation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    translations: list[str] = Field(
        ...,
        description="One translation per input text, in the same order, in the requested language."
    )


class SourceQuote(BaseModel):
    doc_id: str
    source_title: str
    source_type: str
    location: int  # PDF → sayfa no, YouTube → saniye, Web → bölüm no (anlamı source_type belirler)
    quote: str
    match_text: str = ""  # chunk'ta eşleşen özgün metin (PDF içi arama); bulanık eşleşmede alıntıdan farklıdır
    url: str = ""  # yalnızca web araması sonuçlarında: kaynak sayfanın adresi (doc_id boştur)


class ChatResponse(BaseModel):
    chat_id: Optional[str] = None  # Sohbet kaydı eklenince dolacak
    status: Literal["found", "not_found", "summary"]
    document_answer: str
    explanation: str
    evidence: list[SourceQuote]
    # Web araması açıkken: belgeden ayrı web cevabı ve sayfa alıntıları; arama yapılamadıysa kullanıcıya not
    web_answer: str = ""
    web_evidence: list[SourceQuote] = []
    web_notice: str = ""


class ChatListItem(BaseModel):
    chat_id: str
    title: str          # sohbetin ilk kullanıcı mesajı
    doc_ids: list[str]
    updated_at: str     # SQLite CURRENT_TIMESTAMP (UTC), ör. "2026-11-29 10:09:45"
    message_count: int


class ChatHistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str        # kullanıcı mesajı ya da asistanın document_answer'ı
    status: Optional[Literal["found", "not_found", "summary"]] = None  # yalnızca asistan mesajında
    explanation: str = ""
    evidence: list[SourceQuote] = []
    web_answer: str = ""
    web_evidence: list[SourceQuote] = []
    web_notice: str = ""


class ChatHistoryResponse(BaseModel):
    chat_id: str
    doc_ids: list[str]
    messages: list[ChatHistoryMessage]


class QuotaInfo(BaseModel):
    limit: int
    remaining: int
    reset_in_seconds: Optional[int] = None  # kalan hakkın bir artmasına kalan süre; kullanım yoksa boş


class SessionResponse(BaseModel):
    limits_enabled: bool
    window_hours: int
    uploads: QuotaInfo
    questions: QuotaInfo


class DocumentStatusResponse(BaseModel):
    doc_id: str
    title: str
    source_type: str
    status: Literal["processing", "ready", "failed"]  # settings.DOC_STATUS_* değerleri
    error_message: Optional[str] = None
    page_count: Optional[int] = None
    chunk_count: Optional[int] = None
    video_id: Optional[str] = None  # yalnızca YouTube belgesinde: gömülü oynatıcı ve bağlantı için
    source_url: Optional[str] = None  # yalnızca web belgesinde: sayfanın adresi (kanıt bağlantısı için)


class YouTubeUploadRequest(BaseModel):
    url: str


class WebUploadRequest(BaseModel):
    url: str
