"""PDF kaynağı: diskteki adlandırma, boyut sınırlı kaydetme, dosya kontrolü ve metin çıkarma."""
import logging
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import BinaryIO

import pymupdf

from core.config import settings
from core.errors import AppError, FileTooLargeError, InvalidInputError

logger = logging.getLogger(__name__)

PDF_SIGNATURE: bytes = b"%PDF-"
# Uygulamanın diske yazdığı dosya adı: <uuid4>.pdf
STORED_NAME_PATTERN = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.pdf")


def get_pdf_path(doc_id: str) -> str:
    """Belgenin PDF'inin diskteki yolu. Kullanıcının dosya adı yola girmez; yalnızca veritabanında durur."""
    return os.path.join(settings.UPLOAD_DIR, f"{doc_id}.pdf")


def get_stored_doc_id(filename: str) -> str | None:
    """Dosya adı uygulamanın adlandırma biçimindeyse belge kimliğini, değilse None döndürür."""
    match = STORED_NAME_PATTERN.fullmatch(filename)
    return match.group(1) if match else None


def remove_pdf(doc_id: str) -> None:
    """Belgenin PDF'ini diskten siler; dosya yoksa bir şey yapmaz."""
    with suppress(FileNotFoundError):
        os.remove(get_pdf_path(doc_id))


def save_uploaded_pdf(doc_id: str, uploaded_file: BinaryIO) -> str:
    """
    Yüklenen dosyayı bloklar halinde diske kopyalar ve yolunu döndürür. MAX_UPLOAD_BYTES aşılırsa
    kopyalama durur, yarım dosya silinir ve FileTooLargeError fırlatılır.
    """
    pdf_path: str = get_pdf_path(doc_id)
    written: int = 0
    try:
        with open(pdf_path, "wb") as buffer:
            while block := uploaded_file.read(settings.UPLOAD_COPY_BLOCK_BYTES):
                written += len(block)
                if written > settings.MAX_UPLOAD_BYTES:
                    raise FileTooLargeError("file_too_large", limit=settings.MAX_UPLOAD_BYTES // (1024 * 1024))
                buffer.write(block)
    except BaseException:
        remove_pdf(doc_id)
        raise
    return pdf_path


@contextmanager
def _open_pdf(pdf_path: str) -> Iterator[pymupdf.Document]:
    """
    PDF'i açar. PDF olmayan, şifreli ya da okunamayan dosyada InvalidInputError fırlatır; blok içindeki
    ayrıştırma hataları da (bozuk sayfa) aynı şekilde çevrilir.
    """
    with open(pdf_path, "rb") as file:
        # İmza kontrolü olmadan PyMuPDF HTML ve metin dosyalarını da belge olarak açar
        if PDF_SIGNATURE not in file.read(settings.PDF_SIGNATURE_WINDOW_BYTES):
            raise InvalidInputError("pdf_invalid")
    failure: str | None = None
    try:
        with pymupdf.open(pdf_path, filetype="pdf") as doc:
            if not doc.is_pdf:
                raise InvalidInputError("pdf_invalid")
            if doc.needs_pass:
                raise InvalidInputError("pdf_encrypted")
            yield doc
    except AppError:
        raise
    except Exception as error:  # güvenilmeyen dosya: MuPDF farklı türlerde hata fırlatabilir
        failure = type(error).__name__
    # except bloğunun dışında fırlatılır: ayrıştırıcı hatası yaşadıkça dosya Windows'ta açık kalır ve silinemez
    if failure:
        logger.warning(f"PDF okunamadı ({os.path.basename(pdf_path)}): {failure}")
        raise InvalidInputError("pdf_unreadable")


def get_pdf_page_count(pdf_path: str) -> int:
    """PDF'in toplam sayfa sayısını (boş ve görsel sayfalar dahil) döndürür."""
    with _open_pdf(pdf_path) as doc:
        if doc.page_count < 1:
            raise InvalidInputError("pdf_unreadable")
        return doc.page_count


def extract_pages_from_pdf(pdf_path: str) -> list[dict]:
    """
    PDF'i açar ve metni olan her sayfayı {"page_number", "text"} olarak döndürür. Toplam metin
    MAX_PDF_TEXT_CHARS'ı aşarsa okuma durur ve InvalidInputError fırlatılır.
    """
    extracted_pages: list[dict] = []
    total_chars: int = 0
    with _open_pdf(pdf_path) as doc:
        for page_index, page in enumerate(doc):
            text: str = page.get_text("text")
            total_chars += len(text)
            if total_chars > settings.MAX_PDF_TEXT_CHARS:
                raise InvalidInputError("pdf_too_much_text", limit=settings.MAX_PDF_TEXT_CHARS)
            if text.strip():
                extracted_pages.append({
                    "page_number": page_index + 1,
                    "text": text
                })
    return extracted_pages


def check_pdf(pdf_path: str) -> tuple[int, list[dict]]:
    """
    Yükleme isteği içindeki hızlı kontrol: geçerli PDF, sayfa sınırı ve okunabilir metin. Sayfa sayısını ve
    çıkarılan sayfaları döndürür; uymayan dosyada InvalidInputError fırlatır.
    """
    page_count: int = get_pdf_page_count(pdf_path)
    if page_count > settings.MAX_PDF_PAGES:
        raise InvalidInputError("pdf_too_many_pages", limit=settings.MAX_PDF_PAGES, count=page_count)

    pages: list[dict] = extract_pages_from_pdf(pdf_path)
    if not pages:
        raise InvalidInputError("pdf_no_text")
    return page_count, pages
