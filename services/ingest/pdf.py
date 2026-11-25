import os
import shutil
from fastapi import UploadFile
import pymupdf
from core.config import settings

def save_uploaded_pdf(doc_id: str, uploaded_file: UploadFile) -> str:
    """
    Kullanicinin yüklediği PDF dosyasini RAM'i şişirmeden (shutil ile)
    sunucudaki 'uploads' klasörüne kaydeder ve dosya yolunu döndürür.
    """
    safe_filename: str = f"{doc_id}_{uploaded_file.filename}"
    pdf_path: str = os.path.join(settings.UPLOAD_DIR, safe_filename)

    with open(pdf_path, "wb") as buffer:
        shutil.copyfileobj(uploaded_file.file, buffer)

    return pdf_path


def get_pdf_page_count(pdf_path: str) -> int:
    """
    Verilen yoldaki PDF'in toplam sayfa sayisini döndürür (bos ve görsel
    sayfalar dahil; kullanicinin gördügü sayfa sayisi).
    """
    with pymupdf.open(pdf_path) as doc:
        return doc.page_count


def extract_pages_from_pdf(pdf_path: str) -> list[dict]:
    """Verilen dosya yolundaki PDF belgesini açar ve her sayfanin
    metnini sayfa numarasiyla birlikte liste olarak döndürür.
    """
    extracted_pages: list[dict]=[]
    with pymupdf.open(pdf_path) as doc:
        for page_index,page in enumerate(doc):
            text:str = page.get_text("text")
            if text.strip():  # Boş sayfa ise "" döner python boş stringi false kabul eder.
                extracted_pages.append({
                    "page_number": page_index + 1,
                    "text": text
                })
    return extracted_pages

