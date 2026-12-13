"""documents tablosunun (ve taranmış belgelerin ocr_documents satırlarının) sorguları."""
import json

from core.config import settings
from db.connection import get_db_connection

# Belge okunurken eklenen sütun: taranmış sayfası olmayan belgede NULL, diğerinde OCR ile okunan sayfaların JSON listesi
OCR_PAGES_COLUMN: str = "CASE WHEN o.doc_id IS NULL THEN NULL ELSE COALESCE(o.page_numbers, '[]') END AS ocr_pages"


def save_document_record(
        doc_id: str,
        session_id: str,
        title: str,
        source_type: str,
        source_path_or_url: str,
        page_count: int | None,
        chunk_count: int | None,
) -> None:
    """
    Yüklenen belgenin kaydını 'processing' durumunda açar. Embedding modeli ve
    koleksiyon henüz belli olmadığı için boş bırakılır; mark_document_ready doldurur.
    """
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO documents (
                doc_id,
                session_id,
                title,
                source_type,
                source_path_or_url,
                status,
                page_count,
                chunk_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc_id,
                session_id,
                title,
                source_type,
                source_path_or_url,
                settings.DOC_STATUS_PROCESSING,
                page_count,
                chunk_count
            )
        )
        conn.commit()


def save_ocr_record(doc_id: str) -> None:
    """Belgeyi taranmış (OCR bekliyor) olarak işaretler."""
    with get_db_connection() as conn:
        conn.execute("INSERT INTO ocr_documents (doc_id) VALUES (?)", (doc_id,))
        conn.commit()


def set_ocr_pages(doc_id: str, page_numbers: list[int]) -> None:
    """OCR ile okunan sayfa numaralarını yazar."""
    with get_db_connection() as conn:
        conn.execute("UPDATE ocr_documents SET page_numbers = ? WHERE doc_id = ?", (json.dumps(page_numbers), doc_id))
        conn.commit()


def count_pending_ocr_documents() -> int:
    """OCR sırasında bekleyen ya da okunmakta olan belge sayısını döndürür."""
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS total FROM ocr_documents JOIN documents USING (doc_id)
            WHERE status = ? AND page_numbers IS NULL
            """,
            (settings.DOC_STATUS_PROCESSING,)
        ).fetchone()
        return row["total"]


def mark_document_ready(doc_id: str, embedding_model: str, qdrant_collection: str, chunk_count: int) -> None:
    """
    Belgenin embedding'i ve Qdrant kaydı bitince durumunu 'ready' yapar; kullanılan
    modeli, koleksiyonu ve chunk sayısını yazar.
    """
    with get_db_connection() as conn:
        conn.execute(
            """
            UPDATE documents
            SET status = ?, embedding_model = ?, qdrant_collection = ?, chunk_count = ?, error_message = NULL
            WHERE doc_id = ?
            """,
            (settings.DOC_STATUS_READY, embedding_model, qdrant_collection, chunk_count, doc_id)
        )
        conn.commit()


def update_document_title(doc_id: str, title: str) -> None:
    """Belgenin başlığını günceller (başlığı kaynaktan okunan türlerde arka plan işi bulunca yazar)."""
    with get_db_connection() as conn:
        conn.execute("UPDATE documents SET title = ? WHERE doc_id = ?", (title, doc_id))
        conn.commit()


def update_initial_summary(doc_id: str, summary: str, language: str) -> None:
    """Belgenin ön özetini ve özetin dilini (initial_summary, summary_language) yazar."""
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE documents SET initial_summary = ?, summary_language = ? WHERE doc_id = ?",
            (summary, language, doc_id)
        )
        conn.commit()


def mark_document_failed(doc_id: str, error_message: str) -> None:
    """Belgenin durumunu 'failed' yapar ve hata mesajını (core.messages.encode_message biçiminde) yazar."""
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE documents SET status = ?, error_message = ? WHERE doc_id = ?",
            (settings.DOC_STATUS_FAILED, error_message, doc_id)
        )
        conn.commit()


def count_documents_by_status(status: str) -> int:
    """Verilen durumdaki (ör. 'processing') belge sayısını döndürür."""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM documents WHERE status = ?",
            (status,)
        ).fetchone()
        return row["total"]


def count_session_documents_by_status(session_id: str, status: str) -> int:
    """Oturumun verilen durumdaki (ör. 'processing') belge sayısını döndürür."""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM documents WHERE session_id = ? AND status = ?",
            (session_id, status)
        ).fetchone()
        return row["total"]


def fail_stale_processing_documents(error_message: str) -> list[str]:
    """'processing' durumunda kalmış tüm belgeleri 'failed' yapar; güncellenen belgelerin kimliklerini döndürür."""
    with get_db_connection() as conn:
        rows = conn.execute(
            "UPDATE documents SET status = ?, error_message = ? WHERE status = ? RETURNING doc_id",
            (settings.DOC_STATUS_FAILED, error_message, settings.DOC_STATUS_PROCESSING)
        ).fetchall()
        conn.commit()
        return [row["doc_id"] for row in rows]


def find_document_by_location(session_id: str, source_type: str, location: str) -> dict | None:
    """Oturumda aynı kaynağı (tür + adres) taşıyan, başarısız olmayan en yeni belgeyi döndürür; yoksa None."""
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT doc_id, title, status, page_count, chunk_count
            FROM documents
            WHERE session_id = ? AND source_type = ? AND source_path_or_url = ? AND status != ?
            ORDER BY created_at DESC, rowid DESC
            LIMIT 1
            """,
            (session_id, source_type, location, settings.DOC_STATUS_FAILED)
        ).fetchone()
        return dict(row) if row else None


def find_pdf_by_name_and_pages(session_id: str, title: str, page_count: int) -> dict | None:
    """Oturumda aynı adlı ve aynı sayfa sayılı, başarısız olmayan en yeni PDF'i döndürür; yoksa None."""
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT doc_id, title, status, page_count, chunk_count
            FROM documents
            WHERE session_id = ? AND source_type = 'pdf' AND title = ? AND page_count = ? AND status != ?
            ORDER BY created_at DESC, rowid DESC
            LIMIT 1
            """,
            (session_id, title, page_count, settings.DOC_STATUS_FAILED)
        ).fetchone()
        return dict(row) if row else None


def get_all_document_ids() -> set[str]:
    """Bütün oturumların belge kimliklerini döndürür (diskte kaydı olmayan dosyaları bulmak için)."""
    with get_db_connection() as conn:
        return {row["doc_id"] for row in conn.execute("SELECT doc_id FROM documents").fetchall()}


def list_documents(session_id: str) -> list[dict]:
    """Oturumun tüm belgelerini (her durumdakileri) en yeni üstte olacak şekilde döndürür."""
    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT doc_id, title, source_type, source_path_or_url, status, error_message, qdrant_collection,
                   page_count, chunk_count, {OCR_PAGES_COLUMN}
            FROM documents LEFT JOIN ocr_documents o USING (doc_id)
            WHERE session_id = ?
            ORDER BY created_at DESC, documents.rowid DESC
            """,
            (session_id,)
        ).fetchall()
        return [dict(row) for row in rows]


def get_documents_by_ids(doc_ids: list[str], session_id: str, include_shared: bool = False) -> list[dict]:
    """
    Verilen kimliklerden oturuma ait olanların kayıtlarını döndürür; diğerleri listede yer almaz. include_shared açıksa
    bütün oturumlara salt okunur görünen tanıtım belgeleri de döner (yalnızca okuma yolları açar; silme ve analiz açmaz).
    Her kayıtta shared: tanıtım belgesi mi.
    """
    if not doc_ids:
        return []

    placeholders: str = ", ".join(["?"] * len(doc_ids))
    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT
                doc_id,
                title,
                source_type,
                source_path_or_url,
                embedding_model,
                qdrant_collection,
                initial_summary,
                summary_language,
                status,
                error_message,
                page_count,
                chunk_count,
                created_at,
                session_id = ? AS shared,
                {OCR_PAGES_COLUMN}
            FROM documents LEFT JOIN ocr_documents o USING (doc_id)
            WHERE (session_id = ? OR (? AND session_id = ?)) AND doc_id IN ({placeholders})
            """,
            (settings.INTRO_SESSION_ID, session_id, include_shared, settings.INTRO_SESSION_ID, *doc_ids)
        ).fetchall()
        return [{**dict(row), "shared": bool(row["shared"])} for row in rows]


def delete_document_record(doc_id: str) -> None:
    """Belgenin kaydını siler."""
    with get_db_connection() as conn:
        conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
        conn.commit()
