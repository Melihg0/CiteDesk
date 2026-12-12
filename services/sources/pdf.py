"""
PDF kaynağı: diskteki adlandırma, boyut sınırlı kaydetme, dosya kontrolü ve metin çıkarma (taranmış sayfalar OCR ile).
Dosya ayrı bir süreçte ayrıştırılır (python -m services.sources.pdf): MuPDF çalışırken GIL'i bırakmaz, kasıtlı karmaşık
bir dosya sunucunun bütün isteklerini dondurabilir; OCR'ın belleği de süreçle birlikte geri verilir.
"""
import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import BinaryIO

import pymupdf

from core.config import settings
from core.errors import AppError, CostlyInputError, FileTooLargeError, InvalidInputError, TooManyRequestsError
from services.sources.ocr import OcrReader, add_text_layer, is_ocr_available, page_needs_ocr

logger = logging.getLogger(__name__)

PDF_SIGNATURE: bytes = b"%PDF-"
PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]
CHECK_MODULE: str = "services.sources.pdf"
# Alt süreçteki kontrolün ana süreçten aldığı sınırlar (testler çalışırken değiştirebilir)
CHECK_LIMITS: tuple[str, ...] = (
    "MAX_PDF_PAGES", "MAX_PDF_TEXT_CHARS", "PDF_SIGNATURE_WINDOW_BYTES", "OCR_TESSDATA_DIR", "OCR_LANGUAGE",
    "OCR_FALLBACK_LANGUAGE", "OCR_DPI", "OCR_MAX_PAGE_PIXELS", "OCR_MAX_IMAGE_PIXELS", "OCR_MIN_BODY_CHARS",
    "OCR_MARGIN_RATIO", "OCR_MIN_IMAGE_COVERAGE", "OCR_PAGE_TIMEOUT_SECONDS", "OCR_PROCESS_NICENESS",
)
# OCR'lı kopyanın geçici adı: yazım bitince asıl dosyanın yerine geçer
OCR_LAYER_SUFFIX: str = ".ocr"
# Çalışan alt süreçler; sunucu kapanırken sonlandırılır
_processes: set[subprocess.Popen] = set()
_processes_lock = threading.Lock()
_stopping = threading.Event()
_check_slots = threading.BoundedSemaphore(settings.PDF_CHECK_MAX_PARALLEL)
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


def _join_vertical_text(lines: list[str]) -> list[str]:
    """
    Bloğun satırlarını alır; art arda PDF_VERTICAL_TEXT_MIN_LINES ya da daha çok tek karakterli satırı (kenardaki dikey
    yazı) tek satıra birleştirir. Daha kısa diziler (tek haneli sayı, sayfa numarası) olduğu gibi kalır. Boş satır atılır.
    """
    result: list[str] = []
    run: list[str] = []
    for line in [*lines, None]:
        if line is not None and len(line.strip()) == 1:
            run.append(line.strip())
            continue
        # Dikey yazıda kelime arası boşluk satırı olarak gelir: dizinin içindeyse boşluk olur
        if line is not None and not line.strip() and run:
            run.append(" ")
            continue
        letters: list[str] = [char for char in run if char != " "]
        if len(letters) >= settings.PDF_VERTICAL_TEXT_MIN_LINES:
            result.append("".join(run).strip())
        else:
            result.extend(letters)
        run = []
        if line is not None and line.strip():
            result.append(line.strip())
    return result


def _column_ordered_text(page: pymupdf.Page) -> str:
    """
    Yatay sayfanın (slayt) metnini sütun sırasıyla döndürür: metin blokları sol kenarlarına göre sütunlara ayrılır
    (PDF_COLUMN_GAP_POINTS), sütunlar soldan sağa, her sütunun blokları yukarıdan aşağıya okunur. Çizim sırası sayıları
    etiketlerinden ayırdığı için slaytlarda kullanılır.
    """
    blocks: list[tuple] = sorted(
        (block for block in page.get_text("blocks") if block[6] == 0), key=lambda block: block[0],
    )
    columns: list[list[tuple]] = []
    for block in blocks:
        if columns and block[0] - columns[-1][0][0] <= settings.PDF_COLUMN_GAP_POINTS:
            columns[-1].append(block)
        else:
            columns.append([block])
    lines: list[str] = []
    for column in columns:
        for block in sorted(column, key=lambda block: block[1]):
            lines.extend(_join_vertical_text(block[4].split("\n")))
    return "\n".join(lines) + "\n" if lines else ""


def _page_text(page: pymupdf.Page) -> str:
    """Sayfanın metni: yatay sayfada sütun sırası, dikey sayfada MuPDF'in düz metin çıktısı."""
    if page.rect.width > page.rect.height:
        return _column_ordered_text(page)
    return page.get_text("text")


def extract_pages_from_pdf(pdf_path: str) -> list[dict]:
    """
    PDF'i açar ve metni olan her sayfayı {"page_number", "text"} olarak döndürür. Toplam metin
    MAX_PDF_TEXT_CHARS'ı aşarsa okuma durur ve InvalidInputError fırlatılır.
    """
    extracted_pages: list[dict] = []
    total_chars: int = 0
    with _open_pdf(pdf_path) as doc:
        for page_index, page in enumerate(doc):
            text: str = _page_text(page)
            total_chars += len(text)
            if total_chars > settings.MAX_PDF_TEXT_CHARS:
                raise InvalidInputError("pdf_too_much_text", limit=settings.MAX_PDF_TEXT_CHARS)
            if text.strip():
                extracted_pages.append({
                    "page_number": page_index + 1,
                    "text": text
                })
    return extracted_pages


def _has_scanned_page(pdf_path: str) -> bool:
    with _open_pdf(pdf_path) as doc:
        return any(page_needs_ocr(page) for page in doc)


def check_pdf_in_process(pdf_path: str) -> tuple[int, list[dict] | None]:
    """
    Geçerli PDF, sayfa sınırı ve okunabilir metin kontrolünü bu süreçte yapar (yalnızca alt süreç çağırır).
    Sayfa sayısını ve çıkarılan sayfaları döndürür; uymayan dosyada InvalidInputError fırlatır. Taranmış sayfa varsa
    (ve OCR kullanılabiliyorsa) sayfalar None'dır: metni arka planda extract_scanned_pdf çıkarır.
    """
    page_count: int = get_pdf_page_count(pdf_path)
    if page_count > settings.MAX_PDF_PAGES:
        raise InvalidInputError("pdf_too_many_pages", limit=settings.MAX_PDF_PAGES, count=page_count)
    if is_ocr_available() and _has_scanned_page(pdf_path):
        return page_count, None

    pages: list[dict] = extract_pages_from_pdf(pdf_path)
    if not pages:
        raise InvalidInputError("pdf_no_text")
    return page_count, pages


def ocr_pdf_in_process(pdf_path: str) -> tuple[list[dict], list[int]]:
    """
    Bütün sayfaların metnini çıkarır; taranmış sayfalar OCR ile okunur ve asıl sayfanın üstüne görünmez metin yazılır
    (yalnızca alt süreç çağırır). Sayfaları ve OCR ile okunan sayfa numaralarını döndürür. Metni olan sayfaların metni
    extract_pages_from_pdf ile aynıdır.
    """
    pages: list[dict] = []
    ocr_pages: list[int] = []
    layered_path: str = pdf_path + OCR_LAYER_SUFFIX
    layer_saved: bool = False
    reader = OcrReader()
    total_chars: int = 0
    with _open_pdf(pdf_path) as doc:
        for page_number, page in enumerate(doc, start=1):
            text: str = _page_text(page)
            if page_needs_ocr(page):
                _set_page_alarm(settings.OCR_PAGE_TIMEOUT_SECONDS)
                try:
                    reading = reader.read(page)
                except Exception:  # güvenilmeyen görüntü ya da bozuk dil dosyası
                    raise InvalidInputError("pdf_ocr_failed") from None
                # Sayfada kalan az metinden (imza yazısı vb.) kısa bir okuma onun yerine geçmez
                if reading and len(reading.text.strip()) > len(text.strip()):
                    text = reading.text
                    ocr_pages.append(page_number)
                    with suppress(Exception):  # metin katmanı isteğe bağlı: yazılamazsa sayfa işaretlenemez
                        add_text_layer(page, reading)
                pymupdf.TOOLS.store_shrink(100)  # görüntü önbelleği sayfadan sayfaya birikmesin
                _set_page_alarm(0)
            total_chars += len(text)
            if total_chars > settings.MAX_PDF_TEXT_CHARS:
                raise InvalidInputError("pdf_too_much_text", limit=settings.MAX_PDF_TEXT_CHARS)
            if text.strip():
                pages.append({"page_number": page_number, "text": text})
        if ocr_pages:
            with suppress(Exception):
                doc.save(layered_path, garbage=1, deflate=True)
                layer_saved = True
    if not pages:
        raise InvalidInputError("pdf_no_text")
    if layer_saved:
        with suppress(OSError):  # yazılamazsa asıl dosya kalır
            os.replace(layered_path, pdf_path)
    return pages, ocr_pages


def check_pdf(pdf_path: str) -> tuple[int, list[dict] | None]:
    """
    Yükleme isteği içindeki kontrol: check_pdf_in_process'i süre sınırlı bir alt süreçte çalıştırır. Sayfa sayısını
    ve çıkarılan sayfaları (taranmış belgede None) döndürür. Uymayan dosyada InvalidInputError; süre aşılırsa
    CostlyInputError (yükleme hakkı geri verilmez); boş kontrol yeri beklenen sürede açılmazsa TooManyRequestsError.
    """
    if not _check_slots.acquire(timeout=settings.PDF_CHECK_WAIT_SECONDS):
        raise TooManyRequestsError("upload_queue_full")
    try:
        returncode, output = _run_child(pdf_path, "check", settings.PDF_CHECK_TIMEOUT_SECONDS)
    finally:
        _check_slots.release()
    if returncode is None:
        logger.warning(f"PDF kontrolü süre sınırını aştı ({os.path.basename(pdf_path)})")
        raise CostlyInputError("pdf_too_complex", seconds=settings.PDF_CHECK_TIMEOUT_SECONDS)
    result: dict = _read_result(pdf_path, returncode, output, "pdf_unreadable")
    return result["page_count"], result["pages"]


def extract_scanned_pdf(pdf_path: str, page_count: int) -> tuple[list[dict], list[int]]:
    """
    Taranmış sayfalı PDF'in metnini ayrı süreçte çıkarır (arka plan; aynı anda kaç tane çalışacağını çağıran belirler).
    Süre sınırı sayfa sayısıyla büyür. Sayfaları ve OCR ile okunan sayfa numaralarını döndürür; süre aşımı, süreç
    çökmesi ve metin çıkmaması InvalidInputError'dır.
    """
    timeout: float = settings.OCR_BASE_TIMEOUT_SECONDS + settings.OCR_SECONDS_PER_PAGE * page_count
    try:
        returncode, output = _run_child(pdf_path, "ocr", timeout)
    finally:
        with suppress(OSError):
            os.remove(pdf_path + OCR_LAYER_SUFFIX)
    if _stopping.is_set():
        raise InvalidInputError("processing_interrupted")
    # SIGALRM ile ölen süreç: tek sayfa OCR_PAGE_TIMEOUT_SECONDS'ı aştı
    if returncode is None or returncode == -getattr(signal, "SIGALRM", 14):
        logger.warning(f"OCR süre sınırını aştı ({os.path.basename(pdf_path)})")
        raise InvalidInputError("pdf_ocr_timeout")
    result: dict = _read_result(pdf_path, returncode, output, "pdf_ocr_failed")
    return result["pages"], result["ocr_pages"]


def stop_pdf_processes() -> None:
    """Sunucu kapanırken çalışan PDF alt süreçlerini sonlandırır (dakikalar süren OCR kapanışı bekletmesin)."""
    _stopping.set()
    with _processes_lock:
        for process in _processes:
            process.kill()


def _run_child(pdf_path: str, mode: str, timeout_seconds: float) -> tuple[int | None, bytes]:
    """
    PDF alt sürecini başlatır ve (çıkış kodu, stdout) döndürür; süre aşılırsa süreç öldürülür ve çıkış kodu None olur.
    """
    limits: dict = {name: getattr(settings, name) for name in CHECK_LIMITS}
    command: list[str] = [sys.executable, "-m", CHECK_MODULE, os.path.abspath(pdf_path), json.dumps(limits), mode]
    process = subprocess.Popen(
        command, cwd=PROJECT_ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},  # Tesseract tek çekirdek kullansın, sohbete yer kalsın
    )
    with _processes_lock:
        _processes.add(process)
    try:
        output, _ = process.communicate(timeout=timeout_seconds)
        return process.returncode, output
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        return None, b""
    finally:
        with _processes_lock:
            _processes.discard(process)
        if process.poll() is None:
            process.kill()


def _read_result(pdf_path: str, returncode: int, output: bytes, failure_key: str) -> dict:
    """Alt sürecin JSON sonucunu okur; süreç başarısızsa failure_key, girdi hatasında sürecin bildirdiği hata."""
    result: dict | None = None
    if returncode == 0:
        with suppress(ValueError):
            result = json.loads(output)
    if result is None:
        logger.warning(f"PDF süreci başarısız ({os.path.basename(pdf_path)}): çıkış kodu {returncode}")
        raise InvalidInputError(failure_key)
    if "error" in result:
        raise InvalidInputError(result["error"], **result["params"])
    return result


def _set_page_alarm(seconds: int) -> None:
    """
    Linux'ta süresi dolunca alt süreci çekirdek sonlandırır (varsayılan SIGALRM davranışı; C kodu çalışırken de
    işler). 0 iptal eder. Windows'ta yoktur: orada yalnızca toplam süre sınırı vardır.
    """
    if hasattr(signal, "alarm"):
        signal.alarm(seconds)


def _prefer_oom_kill() -> None:
    """Linux'ta bellek biterse çekirdek önce bu alt süreci öldürsün; sunucu süreci ayakta kalır."""
    with suppress(OSError), open("/proc/self/oom_score_adj", "w") as file:
        file.write("1000")


def _run_child_process(pdf_path: str, limits_json: str, mode: str) -> None:
    """
    Alt süreç girişi: sınırları ana süreçten alır, kontrolü ("check") ya da OCR'lı metin çıkarmayı ("ocr") yapar ve
    sonucu JSON olarak gerçek stdout'a yazar ({"page_count", "pages"}, {"pages", "ocr_pages"} ya da
    {"error", "params"}). MuPDF uyarılarını stdout'a yazdığı için stdout boşa yönlenir.
    """
    result_stream = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="ascii")
    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    _prefer_oom_kill()
    for name, value in json.loads(limits_json).items():
        if name in CHECK_LIMITS:
            setattr(settings, name, value)
    try:
        if mode == "ocr":
            if hasattr(os, "nice"):
                os.nice(settings.OCR_PROCESS_NICENESS)  # sohbet istekleri işlemcide öne geçsin
            pages, ocr_pages = ocr_pdf_in_process(pdf_path)
            result: dict = {"pages": pages, "ocr_pages": ocr_pages}
        else:
            page_count, checked_pages = check_pdf_in_process(pdf_path)
            result = {"page_count": page_count, "pages": checked_pages}
    except AppError as error:
        result = {"error": error.message_key, "params": error.params}
    result_stream.write(json.dumps(result, ensure_ascii=True))
    result_stream.close()


if __name__ == "__main__":
    _run_child_process(sys.argv[1], sys.argv[2], sys.argv[3])
