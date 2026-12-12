"""
Taranmış PDF sayfalarının okunması (PyMuPDF'in içindeki Tesseract; yalnızca dil dosyaları gerekir): hangi sayfanın
taranmış olduğu, sayfanın OCR metni ve asıl sayfanın üstüne aranabilir görünmez metin. Yalnızca PDF alt sürecinde çalışır.
"""
import math
import os
from pathlib import Path
from typing import NamedTuple

import pymupdf

from core.config import settings

PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]
INVISIBLE_TEXT: int = 3  # PDF metin çizim kipi: dolgu ve çizgi yok


class PageReading(NamedTuple):
    """Bir sayfanın OCR sonucu. words: (x0, y0, x1, y1, kelime, ...) kutuları; scale: kutudan sayfa birimine çarpan."""

    text: str
    words: list[tuple]
    scale: float


def _tessdata_dir() -> str:
    """Dil dosyalarının klasörü; göreli yol proje köküne göredir."""
    return os.path.join(PROJECT_ROOT, settings.OCR_TESSDATA_DIR)


def _has_language(language: str) -> bool:
    return os.path.isfile(os.path.join(_tessdata_dir(), f"{language}.traineddata"))


def is_ocr_available() -> bool:
    """Ana dilin dosyası yerinde mi. Değilse taranmış sayfalar okunmaz."""
    return _has_language(settings.OCR_LANGUAGE)


def _body_text_chars(page: pymupdf.Page) -> int:
    """Üst ve alt kenar payı (OCR_MARGIN_RATIO) dışındaki metnin boşluksuz karakter sayısı."""
    top: float = page.rect.height * settings.OCR_MARGIN_RATIO
    bottom: float = page.rect.height - top
    total: int = 0
    for block in page.get_text("blocks"):
        if block[6] != 0:
            continue
        box = pymupdf.Rect(block[:4]) * page.rotation_matrix  # ekranda görünen konum
        if top <= (box.y0 + box.y1) / 2 <= bottom:
            total += len("".join(block[4].split()))
    return total


def _image_coverage(page: pymupdf.Page) -> float:
    """Görüntülerin kapladığı alanın sayfaya oranı (en fazla 1)."""
    visible = page.rect * page.derotation_matrix
    area: float = sum(abs(pymupdf.Rect(image["bbox"]) & visible) for image in page.get_image_info())
    return min(1.0, area / abs(visible)) if abs(visible) else 0.0


def page_needs_ocr(page: pymupdf.Page) -> bool:
    """
    Sayfa taranmış mı: gövdesinde neredeyse hiç metin yok (kenardaki imza ya da sayfa numarası yazısı sayılmaz) ve
    görüntüler sayfanın büyük kısmını kaplıyor. Gerçek metni olan sayfalar ve boş sayfalar OCR'lanmaz.
    """
    # Önce görüntü alanı: metin sayfası tek ayrıştırmayla elenir. get_image_info satır içi görüntüleri de sayar
    if _image_coverage(page) < settings.OCR_MIN_IMAGE_COVERAGE:
        return False
    return _body_text_chars(page) < settings.OCR_MIN_BODY_CHARS


def _has_readable_words(text: str) -> bool:
    """Fotoğraf ya da lekeden çıkan anlamsız işaretleri ayırır: en az OCR_MIN_WORDS tane 3+ harf/rakamlı kelime."""
    words: int = sum(1 for word in text.split() if sum(char.isalnum() for char in word) >= 3)
    return words >= settings.OCR_MIN_WORDS


def _recognize(page: pymupdf.Page, language: str) -> PageReading:
    """Sayfayı görüntüye çevirip verilen dille okur; büyük sayfada çözünürlük OCR_MAX_PAGE_PIXELS'a göre düşer."""
    square_inches: float = (page.rect.width / 72) * (page.rect.height / 72)
    dpi: int = min(settings.OCR_DPI, max(1, int(math.sqrt(settings.OCR_MAX_PAGE_PIXELS / square_inches))))
    pixmap = page.get_pixmap(dpi=dpi)  # renkli kalmalı: gri görüntüde pdfocr boş metin veriyor
    data: bytes = pixmap.pdfocr_tobytes(compress=False, language=language, tessdata=_tessdata_dir())
    with pymupdf.open(stream=data) as ocr_document:
        ocr_page = ocr_document[0]
        return PageReading(ocr_page.get_text("text"), ocr_page.get_text("words"), page.rect.width / ocr_page.rect.width)


class OcrReader:
    """
    Bir belgenin taranmış sayfalarını okur. Belge Türkçe modeliyle okunmaya başlar; yeterince metinli ilk sayfada
    Türkçeye özgü harf neredeyse yoksa (İngilizce belge: Türkçe modeli q, w, x'i yanlış okur) belge İngilizce okunur.
    """

    def __init__(self) -> None:
        self.language: str = settings.OCR_LANGUAGE
        self.language_decided: bool = not _has_language(settings.OCR_FALLBACK_LANGUAGE)

    def read(self, page: pymupdf.Page) -> PageReading | None:
        """
        Sayfayı okur; okunabilir kelime çıkmazsa None. Çözülmesi belleği dolduracak kadar büyük görüntüde
        ValueError fırlatır.
        """
        for image in page.get_image_info():
            if image["width"] * image["height"] > settings.OCR_MAX_IMAGE_PIXELS:
                raise ValueError("sayfadaki görüntü çok büyük")
        reading: PageReading = _recognize(page, self.language)
        if not self.language_decided:
            letters: list[str] = [char for char in reading.text if char.isalpha()]
            if len(letters) >= settings.OCR_LANGUAGE_MIN_LETTERS:
                self.language_decided = True
                turkish: int = sum(char in settings.OCR_TURKISH_LETTERS for char in letters)
                if turkish / len(letters) < settings.OCR_MIN_TURKISH_RATIO:
                    self.language = settings.OCR_FALLBACK_LANGUAGE
                    reading = _recognize(page, self.language)
        return reading if _has_readable_words(reading.text) else None


def add_text_layer(page: pymupdf.Page, reading: PageReading) -> None:
    """
    OCR kelimelerini sayfadaki yerlerine görünmez yazar: görüntü değişmez, görüntüleyicide metin aranabilir ve
    alıntı işaretlenebilir. Döndürülmüş sayfanın döndürmesi görünüm korunarak içeriğe işlenir.
    """
    if page.rotation:
        page.remove_rotation()
    page.wrap_contents()  # sayfanın kendi dönüşüm ayarları eklenen metne bulaşmasın
    font = pymupdf.Font("helv")  # Türkçe harfleri de içeren gömülü yazı tipi
    writer = pymupdf.TextWriter(page.rect)
    for x0, y0, x1, y1, word, *_ in reading.words:
        x0, y0, x1, y1 = (value * reading.scale for value in (x0, y0, x1, y1))
        unit_width: float = font.text_length(word, fontsize=1)
        if unit_width > 0 and x1 > x0:
            # Genişliğe göre boyut; noktalı boşluk gibi basık kutularda yazı komşu satırlara taşmasın
            fontsize: float = max(1.0, min((x1 - x0) / unit_width, (y1 - y0) * 1.5))
            writer.append((x0, y1 - (y1 - y0) * 0.2), word, font=font, fontsize=fontsize)
    writer.write_text(page, render_mode=INVISIBLE_TEXT)
