import logging
import time
import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from agents.prompts import get_qwen_query_instruction
from core.config import settings
from core.deadline import remaining_seconds, require_time
from core.errors import (
    DailyQuotaExceededError,
    EmbeddingQuotaExhaustedError,
    ExternalServiceError,
    ServiceBusyError,
    UpstreamError,
)
from db.embedding_usage import add_embedding_usage
from services.embedding.limiter import estimate_embedding_tokens, take_embedding_budget
from services.embedding.quota import get_quota_date, get_remaining_texts, select_embedding_model

logger = logging.getLogger(__name__)
# SDK varsayılanında zaman aşımı yoktur; takılan bir çağrı yükleme sırasını süresiz kilitlemesin
gemini_client = genai.Client(
    api_key=settings.GEMINI_API_KEY,
    http_options=types.HttpOptions(
        timeout=settings.EMBED_DOCUMENT_TIMEOUT_SECONDS * 1000,  # milisaniye
        retry_options=types.HttpRetryOptions(attempts=1),
    ),
)


def _format_texts_for_task(
        texts: list[str],
        model_name: str,
        task: str,
        title: str | None,
) -> list[str]:
    """
    Metinleri modele gönderilecek hale getirir: task_format "prefix" olan modelde
    (gemini-embedding-2) görev önekini, "instruction" olan modelde (Qwen) yalnizca sorgunun
    basina görev cümlesini ekler; digerlerinde metni olduğu gibi döndürür. Hem gönderim
    hem token sayimi bu fonksiyonun çiktisini kullanir.
    """
    task_format: str = settings.EMBEDDING_MODELS[model_name]["task_format"]
    if task_format == "instruction":
        if task == "document":
            return texts
        return [f"Instruct: {get_qwen_query_instruction()}\nQuery:{text}" for text in texts]
    if task_format != "prefix":
        return texts
    if task == "document":
        return [f"title: {title or 'none'} | text: {text}" for text in texts]
    return [f"task: search result | query: {text}" for text in texts]


def _translate_gemini_error(error: genai_errors.APIError) -> ExternalServiceError:
    """
    Gemini hatasını uygulama hatasına çevirir. HTTP 429 ve quotaId içinde "PerDay" günlük kota,
    diğer 429 yoğunluk, kalanlar dış servis hatasıdır.
    """
    detail: str = f"Gemini: {error!r}"
    if error.code != 429:
        return UpstreamError(detail)
    if "PerDay" in str(error):
        return DailyQuotaExceededError(detail)
    return ServiceBusyError(detail)


# =====================================================================
# 1. ADIM: TEK BİR METİN PAKETİNİ (BATCH) VEKTÖRE ÇEVİRME
# =====================================================================
def get_embeddings_batch(
        texts: list[str],
        model_name: str,
        task: str,
        title: str | None = None,
) -> list[list[float]]:
    """
    Verilen saf metinleri modelin sagladigi API'ye gönderir (Gemini veya Cloudflare) ve
    karşiliginda vektör listesi döndürür. task "document" (belge chunk'i) veya "query"
    (kullanici sorusu) olur; görev bilgisi modelin task_format ayarina göre ya metnin basina
    önek/cümle olarak ya da task_type alani ile gider. title yalnizca belge görevinde
    kullanilir. Gemini'de her metin ayri bir Content olarak gider; böylece gemini-embedding-2
    de metin sayisi kadar vektör üretir. Dönen vektör sayisi metin sayisindan farkliysa
    ValueError firlatir. Kota veya veri etiketleme (Qdrant, sayfa no) işlemlerini bilmez.
    """
    if settings.EMBEDDING_MODELS[model_name]["provider"] == "cloudflare":
        return request_cloudflare_embeddings(
            _format_texts_for_task(texts, model_name, task, title), model_name
        )

    config_args: dict = {
        "output_dimensionality": settings.EMBEDDING_MODELS[model_name]["dimension"]
    }
    if settings.EMBEDDING_MODELS[model_name]["task_format"] == "task_type":
        config_args["task_type"] = "RETRIEVAL_DOCUMENT" if task == "document" else "RETRIEVAL_QUERY"
        if task == "document" and title:
            config_args["title"] = title
    if task == "query":
        config_args["http_options"] = types.HttpOptions(timeout=settings.EMBED_QUERY_TIMEOUT_SECONDS * 1000)

    try:
        response = gemini_client.models.embed_content(
            model=model_name,
            contents=[
                types.Content(parts=[types.Part(text=text)])
                for text in _format_texts_for_task(texts, model_name, task, title)
            ],
            config=types.EmbedContentConfig(**config_args)
        )
    except genai_errors.APIError as error:
        raise _translate_gemini_error(error) from error
    except httpx.HTTPError as error:
        raise UpstreamError(f"Gemini: {error!r}") from error

    vectors: list[list[float]] = []

    for emb in response.embeddings:
        vectors.append(emb.values)

    if len(vectors) != len(texts):
        raise ValueError(
            f"{model_name} modeli {len(texts)} metin için {len(vectors)} vektör döndürdü."
        )

    return vectors


# =====================================================================
# 1B. ADIM: CLOUDFLARE'DE TEK BİR METİN PAKETİNİ VEKTÖRE ÇEVİRME
# =====================================================================
def _translate_cloudflare_error(status_code: int, cf_code: int | None, message: str) -> ExternalServiceError:
    """Cloudflare hata kodunu uygulama hatasına çevirir: günlük hak, kapasite ya da dış servis hatası."""
    detail: str = f"Cloudflare (HTTP {status_code}, kod {cf_code}): {message}"
    if cf_code == settings.CLOUDFLARE_DAILY_LIMIT_CODE:
        return DailyQuotaExceededError(detail)
    if cf_code == settings.CLOUDFLARE_CAPACITY_CODE:
        return ServiceBusyError(detail)
    return UpstreamError(detail)


def request_cloudflare_embeddings(texts: list[str], model_name: str) -> list[list[float]]:
    """
    Verilen metinleri Cloudflare Workers AI'a gönderir ve vektör listesini döndürür.
    Kapasite dolu hatasında (3040) ayarlı sayıda yeniden dener; hatalar uygulama hatası olarak
    fırlatılır. Dönen vektör sayısı metin sayısından farklıysa ValueError. Süre bütçesi olan istekte
    (kullanıcı sorgusu) kısa zaman aşımı kullanılır ve süre yetmiyorsa yeni deneme başlatılmaz.
    """
    if not settings.CF_ACCOUNT_ID or not settings.CF_API_TOKEN:
        raise ValueError("CF_ACCOUNT_ID ve CF_API_TOKEN .env dosyasinda tanimli olmali.")
    url: str = f"https://api.cloudflare.com/client/v4/accounts/{settings.CF_ACCOUNT_ID}/ai/run/{model_name}"
    headers: dict = {"Authorization": f"Bearer {settings.CF_API_TOKEN}"}
    timeout: int = (
        settings.CLOUDFLARE_TIMEOUT_SECONDS if remaining_seconds() is None
        else settings.CLOUDFLARE_QUERY_TIMEOUT_SECONDS
    )

    for attempt in range(settings.CLOUDFLARE_RETRY_ATTEMPTS + 1):
        require_time(timeout)
        try:
            response = httpx.post(url, headers=headers, json={"text": texts}, timeout=timeout)
        except httpx.HTTPError as error:
            raise UpstreamError(f"Cloudflare: {error!r}") from error
        if response.status_code == 200:
            break
        try:
            first_error: dict = response.json()["errors"][0]
        except (ValueError, KeyError, IndexError, TypeError):
            first_error = {}
        cf_code: int | None = first_error.get("code")
        if cf_code != settings.CLOUDFLARE_CAPACITY_CODE or attempt == settings.CLOUDFLARE_RETRY_ATTEMPTS:
            raise _translate_cloudflare_error(
                response.status_code, cf_code, first_error.get("message", response.text[:200])
            )
        logger.warning(f"Cloudflare kapasitesi dolu, {settings.CLOUDFLARE_RETRY_WAIT_SECONDS} sn sonra tekrar denenecek.")
        time.sleep(settings.CLOUDFLARE_RETRY_WAIT_SECONDS)

    try:
        vectors: list[list[float]] = response.json()["result"]["data"]
    except (ValueError, KeyError, TypeError) as error:
        raise UpstreamError(f"Cloudflare: beklenmeyen cevap gövdesi ({type(error).__name__})") from error
    if len(vectors) != len(texts):
        raise ValueError(f"{model_name} modeli {len(texts)} metin için {len(vectors)} vektör döndürdü.")
    return vectors


def _pack_texts_for_cloudflare(texts: list[str]) -> list[list[str]]:
    """
    Metinleri sirayi bozmadan, her paket en fazla CLOUDFLARE_MAX_TEXTS_PER_REQUEST metin ve
    CLOUDFLARE_MAX_CHARS_PER_REQUEST toplam karakter olacak sekilde paketlere böler.
    Limiti tek basina asan bir metin kendi paketinde gider.
    """
    batches: list[list[str]] = []
    current: list[str] = []
    current_chars: int = 0
    for text in texts:
        if current and (
            len(current) >= settings.CLOUDFLARE_MAX_TEXTS_PER_REQUEST
            or current_chars + len(text) > settings.CLOUDFLARE_MAX_CHARS_PER_REQUEST
        ):
            batches.append(current)
            current = []
            current_chars = 0
        current.append(text)
        current_chars += len(text)
    if current:
        batches.append(current)
    return batches


def _embed_chunks_with_cloudflare(chunks: list[dict], model_name: str) -> list[list[float]]:
    """
    Chunk'larin metinlerini _pack_texts_for_cloudflare ile paketleyip Cloudflare'e
    sirayla gönderir ve vektörleri sirasiyla döndürür. Cloudflare'de dakikalik sinirlayici
    ve günlük sayaç kullanilmaz.
    """
    texts: list[str] = _format_texts_for_task(
        [chunk["text"] for chunk in chunks], model_name, "document", None
    )
    batches: list[list[str]] = _pack_texts_for_cloudflare(texts)
    all_vectors: list[list[float]] = []
    started_at: float = time.monotonic()
    for batch in batches:
        all_vectors.extend(request_cloudflare_embeddings(batch, model_name))
    logger.info(
        f"Embedding tamamlandı [{model_name}]: {len(chunks)} chunk, {len(batches)} istek, "
        f"{time.monotonic() - started_at:.1f} sn"
    )
    return all_vectors


# =====================================================================
# 2. ADIM: TÜM CHUNK'LARI VEKTÖRLEŞTİRME (GEMİNİ: GLOBAL SINIRLAYICIYLA)
# =====================================================================
def _embed_all_chunks_with_model(
        chunks: list[dict],
        model_name: str,
        title: str,
) -> list[list[float]]:
    """
    Hazir chunk'lari vektörleştirir. Cloudflare modelinde _embed_chunks_with_cloudflare'e
    devreder; Gemini'de global sinirlayicinin (embedding/limiter) her turda izin verdigi
    kadar chunk'lik paketlerle gönderir. Vektörleri chunk sirasiyla döndürür.
    """
    if settings.EMBEDDING_MODELS[model_name]["provider"] == "cloudflare":
        return _embed_chunks_with_cloudflare(chunks, model_name)

    formatted_texts: list[str] = _format_texts_for_task(
        [chunk["text"] for chunk in chunks], model_name, "document", title
    )
    token_costs: list[int] = [estimate_embedding_tokens(text) for text in formatted_texts]

    all_vectors: list[list[float]] = []
    start: int = 0
    batch_count: int = 0
    started_at: float = time.monotonic()
    while start < len(chunks):
        batch_size: int = take_embedding_budget(model_name, token_costs[start:], is_query=False)
        add_embedding_usage(model_name, get_quota_date(), batch_size)
        batch_texts: list[str] = [chunk["text"] for chunk in chunks[start:start + batch_size]]
        all_vectors.extend(get_embeddings_batch(batch_texts, model_name, "document", title))
        start += batch_size
        batch_count += 1

    logger.info(
        f"Embedding tamamlandı [{model_name}]: {len(chunks)} chunk, {sum(token_costs)} token, "
        f"{batch_count} paket, {time.monotonic() - started_at:.1f} sn"
    )
    return all_vectors


# =====================================================================
# 3. ADIM: BELGE BAŞINDA MODEL SEÇİMİ VE VEKTÖRLEŞTİRME
# =====================================================================
def generate_document_embeddings(chunks: list[dict], title: str) -> tuple[list[list[float]], str]:
    """
    Belge parçalarini (title: belge basligi, örn. dosya adi) vektörleştirir. Modeli isten
    önce günlük kalan hakka göre secer (select_embedding_model); belge tek modelle biter.
    Model yarida günlük kota (RPD) hatasi verirse o modelin sayaci limite esitlenir ve
    siradaki modelle bastan baslanir; diger hatalar (dakikalik 429, 5xx) yukari firlatilir.
    Cloudflare günlük hak hatasi (3036) verirse o model bu istekte dislanir; hiçbir model
    yetmezse EmbeddingQuotaExhaustedError firlatir.
    Geriye (üretilen_vektörler, kullanilan_model_adi) ikilisini döndürür.
    """
    excluded: set[str] = set()
    while True:
        used_model: str | None = select_embedding_model(len(chunks), excluded)
        if used_model is None:
            raise EmbeddingQuotaExhaustedError("Hiçbir embedding modelinin günlük hakki bu belgeye yetmiyor.")
        try:
            vectors: list[list[float]] = _embed_all_chunks_with_model(
                chunks=chunks,
                model_name=used_model,
                title=title
            )
            return vectors, used_model
        except DailyQuotaExceededError:
            if settings.EMBEDDING_MODELS[used_model]["provider"] == "gemini":
                logger.warning(f"{used_model} günlük kotasi doldu, sayaç limite esitlenip siradaki modele geçiliyor.")
                add_embedding_usage(used_model, get_quota_date(), get_remaining_texts(used_model))
            else:
                logger.warning(f"{used_model} günlük hakki doldu, bu istekte dislaniyor.")
                excluded.add(used_model)


# =====================================================================
# 4. ADIM: KULLANICI SORUSUNU (TEK METİN) VEKTÖRE ÇEVİRME
# =====================================================================
def generate_query_embedding(query_text: str, model_name: str) -> list[float]:
    """
    Kullanicinin sorduğu tek bir soru metnini, belgenin 
    kaydedildiği Sticky Routing modelini kullanarak 
    arama vektörüne çevirir. Gemini modellerinde: günlük hak bittiyse
    EmbeddingQuotaExhaustedError; göndermeden önce global sinirlayicidan bütçe alir,
    bütçe bekleme süresi içinde bulunamazsa EmbeddingRateLimitError firlatir.
    Cloudflare'de sinirlayici ve sayaç yoktur.
    """
    if settings.EMBEDDING_MODELS[model_name]["provider"] == "gemini":
        remaining: int | None = get_remaining_texts(model_name)
        if remaining is not None and remaining < 1:
            raise EmbeddingQuotaExhaustedError(f"{model_name} modelinin günlük hakki bitti.")
        query_tokens: int = estimate_embedding_tokens(
            _format_texts_for_task([query_text], model_name, "query", None)[0]
        )
        take_embedding_budget(model_name, [query_tokens], is_query=True)
        require_time(settings.EMBED_QUERY_TIMEOUT_SECONDS)  # sayaca yazmadan önce: gönderilmeyen sorgu sayılmasın
        add_embedding_usage(model_name, get_quota_date(), 1)
    vectors: list[list[float]] = get_embeddings_batch(
        texts=[query_text],
        model_name=model_name,
        task="query"
    )
    return vectors[0]