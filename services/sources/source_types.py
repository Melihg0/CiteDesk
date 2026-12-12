"""Kaynak türlerinin ortak tanımları: türün kendine özgü işleri (kontrol, metin çıkarma, chunk'lama)."""
from collections.abc import Callable
from typing import NamedTuple

from services.sources.chunking import chunk_extracted_pages


class ExtractedSource(NamedTuple):
    """
    Bir kaynaktan çıkarılan metin. parts: {"page_number": konum, "text": metin} parçaları.
    title: kaynak başlığını kendisi bulan türlerde (YouTube) gerçek başlık; yoksa None (kayıttaki başlık kalır).
    ocr_pages: taranmış PDF'te OCR ile okunan sayfa numaraları.
    """

    parts: list[dict]
    title: str | None = None
    ocr_pages: list[int] | None = None


class SourceType(NamedTuple):
    """
    Bir kaynak türünün kendine özgü işleri (location: dosya yolu ya da adres).
    check: istek içinde yapılan hızlı kontrol; (sayfa sayısı, parçalar) döndürür. Metin istekte
    çıkarılmıyorsa parçalar None olur ve arka planda extract (ya da extract_scanned) çağrılır.
    extract: metni parçalara çıkarır; metin yoksa InvalidInputError.
    extract_scanned: (location, sayfa sayısı) alan yavaş çıkarma (OCR). Doluysa parçalar None olduğunda extract
    yerine bu, kendi sırasında çağrılır; diğer yüklemeler beklemez.
    chunk: parçaları chunk'lara böler (her chunk "chunk_index", "page_number", "text" taşır).
    empty_text_key: chunk çıkmazsa fırlatılan InvalidInputError'ın mesaj anahtarı.
    """

    check: Callable[[str], tuple[int | None, list[dict] | None]]
    extract: Callable[[str], ExtractedSource] | None = None
    chunk: Callable[[list[dict]], list[dict]] = chunk_extracted_pages
    empty_text_key: str = "pdf_no_text"
    extract_scanned: Callable[[str, int], ExtractedSource] | None = None
