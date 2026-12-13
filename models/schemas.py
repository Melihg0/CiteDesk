# DOSYA YOLU: models/schemas.py
from typing import Annotated, Literal, Optional
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator


def _require_utf8(value: str) -> str:
    """
    Tek başına surrogate içeren metni (JSON'da "\\ud800") reddeder: veritabanına ve dış servislere kodlanamaz.
    UnicodeEncodeError bir ValueError'dır; istek 422 alır.
    """
    value.encode("utf-8")
    return value


# İsteklerdeki kullanıcı metni: geçerli UTF-8'e kodlanabilmeli
Utf8Str = Annotated[str, AfterValidator(_require_utf8)]


class ChatRequest(BaseModel):
    doc_ids: list[Utf8Str] = Field(
        ...,
        min_length=1,
        description="Sohbete dahil edilen kaynaklarin (PDF, YouTube, Web) doc_id listesi."
    )
    message: Utf8Str
    chat_id: Optional[Utf8Str] = None  # Devam eden sohbetin kimliği; boşsa yeni sohbet açılır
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


class LegalParty(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., description="Party name as written in the document, without address or defined-term phrases.")
    role: str = Field(..., description="The party's role in the document, in the requested language.")


class LegalKeyClause(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Alan sırası önemli: model önce alıntıyı kopyalar, açıklamayı ona dayandırır
    quote: str = Field(..., description="Verbatim sentence copied from the DOCUMENT, never translated.")
    title: str = Field(..., description="A few words naming the clause, in the requested language.")
    explanation: str = Field(..., description="One sentence on what the clause means in practice, in the requested language.")


class LegalRedFlag(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote: str = Field(..., description="Verbatim sentence copied from the DOCUMENT, never translated.")
    title: str = Field(..., description="A few words naming the risk, in the requested language.")
    severity: Literal["high", "medium", "low"]
    against_party: str = Field(..., description="Name of the party the clause works against, exactly as in parties.")
    explanation: str = Field(..., description="One or two sentences on the risk for that party, in the requested language.")


class LegalNegotiableTerm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote: str = Field(..., description="The current wording, copied verbatim from the DOCUMENT, never translated.")
    suggested_change: str = Field(..., description="A concrete alternative the party could ask for, in the requested language.")


class LegalAnalysis(BaseModel):
    """
    Hukuk analizi modelinin cevabı. Adet sınırları (taraf 2–3, kilit madde 3–5, bayrak 2–4, şart 1–3) ve risk
    skorunun 0–100 aralığı şemada değil prompt'ta ve kodda: Groq'un strict JSON modunda doğrulanmamış anahtarlar eklenmez.
    """

    model_config = ConfigDict(extra="forbid")

    # Alan sırası önemli: model önce belgeyi tanımlar, kilit maddeleri bulur, sonra riskleri ve skoru yazar
    parties: list[LegalParty]
    summary: str = Field(..., description="Three to five sentences describing the document, in the requested language.")
    key_clauses: list[LegalKeyClause]
    red_flags: list[LegalRedFlag]
    negotiable_terms: list[LegalNegotiableTerm]
    risk_score: int = Field(..., description="0 to 100: how one-sided and risky the document is overall.")


class SourceQuote(BaseModel):
    doc_id: str
    source_title: str
    source_type: str
    location: int  # PDF → sayfa no, YouTube → saniye, Web → bölüm no (anlamı source_type belirler)
    quote: str
    match_text: str = ""  # chunk'ta eşleşen özgün metin (PDF içi arama); bulanık eşleşmede alıntıdan farklıdır
    url: str = ""  # yalnızca web araması sonuçlarında: kaynak sayfanın adresi (doc_id boştur)
    unofficial: bool = False  # hukuk sohbetinde Türkçe sorunun web sonucu resmi mevzuat sitelerinden değilse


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
    title: str          # sohbetin ilk kullanıcı mesajı (henüz soru sorulmamış hukuk sohbetinde boş)
    doc_ids: list[str]
    mode: Literal["general", "legal"] = "general"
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
    mode: Literal["general", "legal"] = "general"
    messages: list[ChatHistoryMessage]


class LegalAnalysisRequest(BaseModel):
    doc_id: Utf8Str
    # Analizin dili; boşsa arayüz dili. Arayüz dili sonradan değişse de analiz yeniden üretilmez
    language: Optional[Literal["tr", "en"]] = None


class LegalAnalysisStarted(BaseModel):
    chat_id: str        # analizle birlikte açılan hukuk sohbeti (already_exists ise mevcut analizin sohbeti)
    doc_id: str
    status: Literal["processing", "ready"]
    already_exists: bool = False   # belgenin oturumda hazır ya da işlenen analizi vardı, yenisi başlatılmadı


class LegalSourceRef(BaseModel):
    """Analiz maddesinin belgedeki dayanağı: alıntı doğrulandıysa konumu (sayfa / bölüm) ve belgede eşleşen metin."""

    quote: str
    verified: bool
    location: Optional[int] = None
    match_text: str = ""


class LegalKeyClauseView(LegalSourceRef):
    title: str
    explanation: str


class LegalRedFlagView(LegalSourceRef):
    title: str
    severity: Literal["high", "medium", "low"]
    against_party: str
    explanation: str


class LegalNegotiableTermView(LegalSourceRef):
    suggested_change: str


class LegalAnalysisView(BaseModel):
    """Kullanıcıya giden analiz. Risk skoru sayı olarak gitmez: yalnızca renk düzeyi (risk_level)."""

    parties: list[LegalParty]
    summary: str
    risk_level: Literal["low", "medium", "high"]
    key_clauses: list[LegalKeyClauseView]
    red_flags: list[LegalRedFlagView]          # önem derecesine göre sıralı
    negotiable_terms: list[LegalNegotiableTermView]


class LegalAnalysisResponse(BaseModel):
    chat_id: str
    doc_id: str
    status: Literal["processing", "ready", "failed"]
    language: Literal["tr", "en"]               # analizin yazıldığı dil
    partial: bool                               # Groq yedeğiyle belgenin yalnızca bir kısmına bakıldı
    error_message: Optional[str] = None
    analysis: Optional[LegalAnalysisView] = None


class QuotaInfo(BaseModel):
    limit: int
    remaining: int
    reset_in_seconds: Optional[int] = None  # kalan hakkın bir artmasına kalan süre; kullanım yoksa boş


class SessionResponse(BaseModel):
    limits_enabled: bool
    window_hours: int
    uploads: QuotaInfo
    questions: QuotaInfo
    analyses: QuotaInfo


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
    ocr_pages: Optional[list[int]] = None  # yalnızca taranmış sayfalı PDF'te: OCR ile okunan sayfalar (okunana dek boş)
    shared: bool = False  # tanıtım belgesi: bütün oturumlara salt okunur görünür, silinemez
    intro_language: Optional[str] = None  # yalnızca tanıtım belgesinde: belgenin dili (tr / en)


class YouTubeUploadRequest(BaseModel):
    url: Utf8Str


class WebUploadRequest(BaseModel):
    url: Utf8Str
