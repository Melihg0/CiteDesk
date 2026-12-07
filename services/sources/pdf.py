import os
import shutil
from typing import BinaryIO

import pymupdf

from core.config import settings
from core.errors import InvalidInputError


def get_pdf_path(doc_id: str, filename: str) -> str:
    """Belgenin PDF'inin diskteki yolunu adlandırma kuralından kurar."""
    return os.path.join(settings.UPLOAD_DIR, f"{doc_id}_{filename}")


def save_uploaded_pdf(doc_id: str, filename: str, uploaded_file: BinaryIO) -> str:
    """
    Yüklenen PDF'i RAM'i şişirmeden (shutil ile) uploads klasörüne kaydeder
    ve dosya yolunu döndürür.
    """
    pdf_path: str = get_pdf_path(doc_id, filename)

    with open(pdf_path, "wb") as buffer:
        shutil.copyfileobj(uploaded_file, buffer)

    return pdf_path


def get_pdf_page_count(pdf_path: str) -> int:
    """PDF'in toplam sayfa sayısını (boş ve görsel sayfalar dahil) döndürür."""
    with pymupdf.open(pdf_path) as doc:
        return doc.page_count


def extract_pages_from_pdf(pdf_path: str) -> list[dict]:
    """PDF'i açar ve metni olan her sayfayı {"page_number", "text"} olarak döndürür."""
    extracted_pages: list[dict] = []
    with pymupdf.open(pdf_path) as doc:
        for page_index, page in enumerate(doc):
            text: str = page.get_text("text")
            if text.strip():
                extracted_pages.append({
                    "page_number": page_index + 1,
                    "text": text
                })
    return extracted_pages


def check_pdf(pdf_path: str) -> tuple[int, list[dict]]:
    """
    Yükleme isteği içindeki hızlı kontrol: sayfa sınırı ve okunabilir metin. Sayfa sayısını ve
    çıkarılan sayfaları döndürür; uymayan PDF'te InvalidInputError fırlatır.
    """
    page_count: int = get_pdf_page_count(pdf_path)
    if page_count > settings.MAX_PDF_PAGES:
        raise InvalidInputError("pdf_too_many_pages", limit=settings.MAX_PDF_PAGES, count=page_count)

    pages: list[dict] = extract_pages_from_pdf(pdf_path)
    if not pages:
        raise InvalidInputError("pdf_no_text")
    return page_count, pages
