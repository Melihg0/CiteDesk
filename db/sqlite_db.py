import json
import os
import sqlite3
from contextlib import contextmanager
from core.config import settings

@contextmanager
def get_db_connection():
    """SQLite veritabanina güvenli bağlanti açar ve işi bitince otomatik kapatir."""
    conn = sqlite3.connect(settings.SQLITE_DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    # WAL modu: Aynı anda okuma ve yazma yapılabilmesini sağlar (kilitlenmeyi önler)
    conn.execute("PRAGMA journal_mode=WAL;")
      # Foreign Keys: Tablolardaki FOREIGN KEY kurallarını aktif hale getirir
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
    finally:
        conn.close()

def init_sqlite():
    """SQLite veritabanini ve tablolarini olusturur."""
    os.makedirs(os.path.dirname(settings.SQLITE_DB_PATH), exist_ok=True)
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)

    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                doc_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_path_or_url TEXT,
                embedding_model TEXT,
                qdrant_collection TEXT,
                initial_summary TEXT,
                summary_language TEXT,
                status TEXT NOT NULL DEFAULT 'processing',
                error_message TEXT,
                page_count INTEGER,
                chunk_count INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                chat_id TEXT PRIMARY KEY,
                doc_ids_json TEXT NOT NULL,
                mode TEXT NOT NULL,
                cumulative_summary TEXT DEFAULT '',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                references_json TEXT DEFAULT '{}',
                is_summarized INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (chat_id) REFERENCES chats (chat_id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS embedding_usage (
                model_name TEXT NOT NULL,
                usage_date TEXT NOT NULL,
                used_texts INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (model_name, usage_date)
            )
        """)
        conn.commit()

def save_document_record(
        doc_id: str,
        title: str,
        source_type: str,
        source_path_or_url: str,
        page_count: int,
        chunk_count: int
) -> None:
    """
    Yüklenen belgenin kaydini 'processing' durumunda açar. Embedding modeli ve
    koleksiyon henüz belli olmadigi için bos birakilir; mark_document_ready doldurur.
    """
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO documents (
                doc_id,
                title,
                source_type,
                source_path_or_url,
                status,
                page_count,
                chunk_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc_id,
                title,
                source_type,
                source_path_or_url,
                settings.DOC_STATUS_PROCESSING,
                page_count,
                chunk_count
            )
        )
        conn.commit()


def mark_document_ready(doc_id: str, embedding_model: str, qdrant_collection: str) -> None:
    """
    Belgenin embedding'i ve Qdrant kaydi bitince durumunu 'ready' yapar ve
    kullanilan modeli ile koleksiyonu yazar.
    """
    with get_db_connection() as conn:
        conn.execute(
            """
            UPDATE documents
            SET status = ?, embedding_model = ?, qdrant_collection = ?, error_message = NULL
            WHERE doc_id = ?
            """,
            (settings.DOC_STATUS_READY, embedding_model, qdrant_collection, doc_id)
        )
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
    """Belgenin durumunu 'failed' yapar ve kullaniciya gösterilecek hata mesajini yazar."""
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE documents SET status = ?, error_message = ? WHERE doc_id = ?",
            (settings.DOC_STATUS_FAILED, error_message, doc_id)
        )
        conn.commit()


def count_documents_by_status(status: str) -> int:
    """Verilen durumdaki (ör. 'processing') belge sayisini döndürür."""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM documents WHERE status = ?",
            (status,)
        ).fetchone()
        return row["total"]


def fail_stale_processing_documents(error_message: str) -> int:
    """
    'processing' durumunda kalmis tüm belgeleri 'failed' yapar (sunucu açilisinda çagrilir;
    islem sunucu kapanirken yarida kalmistir). Güncellenen belge sayisini döndürür.
    """
    with get_db_connection() as conn:
        cursor = conn.execute(
            "UPDATE documents SET status = ?, error_message = ? WHERE status = ?",
            (settings.DOC_STATUS_FAILED, error_message, settings.DOC_STATUS_PROCESSING)
        )
        conn.commit()
        return cursor.rowcount

def list_documents() -> list[dict]:
    """
    Tüm belgeleri (her durumdakileri) en yeni üstte olacak şekilde döndürür.
    """
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT doc_id, title, source_type, status, error_message, page_count, chunk_count
            FROM documents
            ORDER BY created_at DESC, rowid DESC
            """
        ).fetchall()
        return [dict(row) for row in rows]


def get_document_by_ids(doc_ids: list[str]) -> list[dict]:
    """
    Belge kimliğine göre SQLite documents tablosundan belge kayitlarini getirir.
    """
    if not doc_ids:
        return []

    placeholders: str = ", ".join(["?"] * len(doc_ids))
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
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
                created_at
            FROM documents
            WHERE doc_id IN ({placeholders})
            """,
            tuple(doc_ids)
        )
        rows = cursor.fetchall()
        
        results: list[dict] = []
        for row in rows:
            results.append(dict(row))

        return results

def get_embedding_usage(model_name: str, usage_date: str) -> int:
    """
    Verilen modelin o günkü (örn. "2026-11-19") embedding için kullandiği toplam metin
    sayisini döndürür. Kayit yoksa 0 döner.
    """
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT used_texts FROM embedding_usage WHERE model_name = ? AND usage_date = ?",
            (model_name, usage_date)
        ).fetchone()
        return row["used_texts"] if row else 0

def add_embedding_usage(model_name: str, usage_date: str, count: int) -> None:
    """
    Verilen modelin o günkü metin sayacina count ekler. Kayit yoksa olusturur;
    tek atomik komut oldugu için ayni anda iki yükleme olsa bile toplam doğru kalir.
    """
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO embedding_usage (model_name, usage_date, used_texts)
            VALUES (?, ?, ?)
            ON CONFLICT(model_name, usage_date)
            DO UPDATE SET used_texts = used_texts + excluded.used_texts
            """,
            (model_name, usage_date, count)
        )
        conn.commit()

def get_chat(chat_id: str) -> dict | None:
    """
    Verilen chat_id'nin sohbet kaydini (chats tablosu) döndürür. Sohbet yoksa None döner.
    doc_ids_json ham metin olarak gelir.
    """
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT chat_id, doc_ids_json, mode, cumulative_summary, updated_at FROM chats WHERE chat_id = ?",
            (chat_id,)
        ).fetchone()
        return dict(row) if row else None

def list_chats(limit: int) -> list[dict]:
    """
    Sohbetleri son etkinliğe göre en yeni üstte döndürür. Her öğe: chat_id, doc_ids_json (ham metin),
    updated_at, title (sohbetin ilk kullanıcı mesajı) ve message_count.
    """
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                c.chat_id,
                c.doc_ids_json,
                c.updated_at,
                (SELECT m.content FROM chat_messages m
                 WHERE m.chat_id = c.chat_id AND m.role = 'user' ORDER BY m.id LIMIT 1) AS title,
                (SELECT COUNT(*) FROM chat_messages m WHERE m.chat_id = c.chat_id) AS message_count
            FROM chats c
            ORDER BY c.updated_at DESC, c.rowid DESC
            LIMIT ?
            """,
            (limit,)
        ).fetchall()
        return [dict(row) for row in rows]

def save_chat_exchange(
        chat_id: str,
        doc_ids: list[str],
        mode: str,
        user_message: str,
        assistant_content: str,
        references: dict,
) -> None:
    """
    Bir soru-cevap çiftini tek işlemde kaydeder: sohbet yoksa olusturur (mode yalnizca
    olusturulurken yazilir), varsa doc_ids_json ve updated_at'i günceller; sonra kullanici
    ve asistan mesajlarini ekler. Hata olursa hiçbir sey kaydedilmez.
    """
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO chats (chat_id, doc_ids_json, mode)
            VALUES (?, ?, ?)
            ON CONFLICT(chat_id)
            DO UPDATE SET doc_ids_json = excluded.doc_ids_json, updated_at = CURRENT_TIMESTAMP
            """,
            (chat_id, json.dumps(doc_ids), mode)
        )
        conn.execute(
            "INSERT INTO chat_messages (chat_id, role, content) VALUES (?, 'user', ?)",
            (chat_id, user_message)
        )
        conn.execute(
            "INSERT INTO chat_messages (chat_id, role, content, references_json) VALUES (?, 'assistant', ?, ?)",
            (chat_id, assistant_content, json.dumps(references, ensure_ascii=False))
        )
        conn.commit()

def get_recent_messages(chat_id: str, limit: int) -> list[dict]:
    """
    Sohbetin son limit mesajini eskiden yeniye dogru sirali döndürür. Her öge
    {"role", "content", "references"} biçimindedir; references sözlük olarak gelir.
    """
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT role, content, references_json FROM chat_messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
            (chat_id, limit)
        ).fetchall()

    return [
        {"role": row["role"], "content": row["content"], "references": json.loads(row["references_json"])}
        for row in reversed(rows)
    ]