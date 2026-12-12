"""
Uygulamanın hata sınıfları. Servisler ve sağlayıcı adaptörleri yalnızca bunları fırlatır;
HTTP durum koduna çevirme main.py'dedir. Her hata, kullanıcıya gösterilecek metnin
anahtarını (core/messages.py) taşır.
"""
from enum import StrEnum

from core.config import settings


class AppError(Exception):
    """
    Bütün uygulama hatalarının tabanı. message_key kullanıcıya gidecek metni seçer,
    params metindeki yer tutucuları doldurur.
    """

    message_key: str = "unexpected"

    def __init__(self, message_key: str | None = None, **params: object) -> None:
        self.message_key = message_key or type(self).message_key
        self.params = params
        super().__init__(self.message_key)


# ---------- İsteğin kendisinden kaynaklanan hatalar ----------
class InvalidInputError(AppError):
    """İstek geçersiz."""


class CostlyInputError(InvalidInputError):
    """İstek geçersiz ve kontrolü sunucuya pahalıya mal oldu (ör. süre sınırına kadar ayrıştırılan dosya): yükleme hakkı geri verilmez."""


class ForbiddenError(AppError):
    """İstek bu yoldan kabul edilmiyor (ör. başka bir siteden gönderilen tarayıcı isteği)."""


class NotFoundError(AppError):
    """İstenen kayıt veya dosya yok."""


class ConflictError(AppError):
    """Kayıt var ama bu işlem için uygun durumda değil."""


class FileTooLargeError(AppError):
    """Yüklenen dosya boyut sınırını aşıyor."""


class TooManyRequestsError(AppError):
    """Uygulamanın kendi sınırı doldu."""


# ---------- Dış servis hataları ----------
class ExternalServiceError(AppError):
    """
    Dış servis hatalarının tabanı. İsteğe bağlı adımlar bunu yakalayıp devam eder.
    Kullanıcı mesajı sınıftan gelir; verilen log_detail yalnızca log'da görünür ve kısaltılır
    (sağlayıcının hata gövdesi kullanıcı ya da belge metni içerebilir).
    """

    def __init__(self, log_detail: str = "") -> None:
        super().__init__()
        self.args = ((log_detail or self.message_key)[:settings.LOG_ERROR_MAX_CHARS],)


class ServiceBusyError(ExternalServiceError):
    """Sağlayıcının kotası veya kapasitesi dolu."""

    message_key = "service_busy"


class DailyQuotaExceededError(ServiceBusyError):
    """Sağlayıcı bu modelin günlük hakkının bittiğini bildirdi."""


class EmbeddingRateLimitError(ServiceBusyError):
    """Sorgu, bekleme süresi içinde dakikalık embedding bütçesi bulamadı."""


class EmbeddingQuotaExhaustedError(ServiceBusyError):
    """Hiçbir embedding modelinin günlük hakkı istenen işi karşılamıyor."""


class UpstreamError(ExternalServiceError):
    """Dış servis hata döndürdü ya da kullanılabilir cevap vermedi."""

    message_key = "upstream_failed"


class YouTubeTextUnavailableError(UpstreamError):
    """YouTube'dan ya da Whisper'dan videonun metni alınamadı (IP engeli, kapalı servis, hata)."""

    message_key = "youtube_text_unavailable"


class YouTubeBlockedError(YouTubeTextUnavailableError):
    """YouTube sunucunun IP'sini engelledi ya da istek sınırı koydu; bir süre YouTube'a istek atılmaz."""

    message_key = "youtube_blocked"


class WebFetchError(UpstreamError):
    """
    Web sayfası getirilemedi (site yanıt vermedi, hata kodu döndürdü, erişimi engelledi). Kullanıcı mesajı
    duruma göre seçilir: message_key verilmezse "web_unreachable".
    """

    message_key = "web_unreachable"

    def __init__(self, log_detail: str = "", *, message_key: str | None = None, **params: object) -> None:
        super().__init__(log_detail)
        self.message_key = message_key or type(self).message_key
        self.params = params


class WebSearchError(UpstreamError):
    """Web araması sonuç vermedi: sağlayıcılar hata verdi, sonuç boş döndü ya da hiçbir sayfa okunamadı."""

    message_key = "web_search_failed"


class LLMChainUnavailableError(ServiceBusyError):
    """Zincirdeki hiçbir model kullanılabilir cevap vermedi ya da süre yetmedi."""


class FailureReason(StrEnum):
    """Tek bir model denemesinin başarısızlık nedeni; zincirin ne yapacağını belirler."""

    OVERLOADED = "overloaded"      # 5xx, zaman aşımı, yarıda kopan bağlantı
    UNREACHABLE = "unreachable"    # sağlayıcıya bağlanılamadı
    MINUTE_LIMIT = "minute_limit"  # dakikalık 429
    DAILY_LIMIT = "daily_limit"    # günlük 429
    REJECTED = "rejected"          # diğer 4xx: istek ya da model reddedildi
    BAD_OUTPUT = "bad_output"      # model cevap verdi ama cevap kullanılamıyor


class ModelCallError(UpstreamError):
    """Zincirdeki tek bir model denemesi başarısız oldu; sağlayıcı adaptörü fırlatır, zincir yakalar."""

    def __init__(self, reason: FailureReason, log_detail: str = "") -> None:
        super().__init__(log_detail)
        self.reason = reason


class VectorStoreError(UpstreamError):
    """Qdrant hata verdi ya da ona ulaşılamadı."""

    message_key = "vector_store_failed"
