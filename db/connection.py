import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from core.config import settings


@contextmanager
def get_db_connection() -> Iterator[sqlite3.Connection]:
    """SQLite veritabanına bağlantı açar ve iş bitince kapatır."""
    conn = sqlite3.connect(settings.SQLITE_DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    # WAL modu: aynı anda okuma ve yazma yapılabilmesini sağlar (kilitlenmeyi önler)
    conn.execute("PRAGMA journal_mode=WAL;")
    # Tablolardaki FOREIGN KEY kurallarını etkinleştirir
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
    finally:
        conn.close()


def init_sqlite() -> None:
    """Veritabanı ve uploads klasörlerini ve bütün tabloları oluşturur."""
    os.makedirs(os.path.dirname(settings.SQLITE_DB_PATH), exist_ok=True)
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)

    with get_db_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Oturumdan belgeye zincirleme silme yok: önce Qdrant noktaları ve dosya silinir, kayıt en son
        conn.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                doc_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES sessions (session_id),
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
        # Taranmış sayfa içeren PDF'ler. page_numbers: NULL henüz okunmadı, JSON liste OCR ile okunan sayfalar
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ocr_documents (
                doc_id TEXT PRIMARY KEY REFERENCES documents (doc_id) ON DELETE CASCADE,
                page_numbers TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                chat_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES sessions (session_id),
                doc_ids_json TEXT NOT NULL,
                mode TEXT NOT NULL,
                cumulative_summary TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                references_json TEXT DEFAULT '{}',
                is_summarized INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (chat_id) REFERENCES chats (chat_id) ON DELETE CASCADE
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS embedding_usage (
                model_name TEXT NOT NULL,
                usage_date TEXT NOT NULL,
                used_texts INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (model_name, usage_date)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS llm_usage (
                model_name TEXT NOT NULL,
                usage_date TEXT NOT NULL,
                used_requests INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (model_name, usage_date)
            )
        """)
        # Hukuk analizi hukuk sohbetine bağlıdır; zincirleme silme yok: sohbet, oturum ve belge silme yolları siler
        conn.execute("""
            CREATE TABLE IF NOT EXISTS legal_analyses (
                chat_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                doc_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'processing',
                language TEXT NOT NULL,
                partial INTEGER,
                result_json TEXT,
                model TEXT,
                error_message TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Kelime araması (FTS5, BM25): yalnızca search_text (normalleştirilmiş chunk metni) dizinlenir; diğer sütunlar
        # chunk'ın kendisidir (komşu chunk ve belgenin tamamı Qdrant'a gitmeden buradan okunur)
        conn.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS chunk_search USING fts5 (
                search_text,
                doc_id UNINDEXED,
                chunk_index UNINDEXED,
                page_number UNINDEXED,
                text UNINDEXED,
                timeline_json UNINDEXED,
                tokenize = 'unicode61 remove_diacritics 2'
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_session ON documents (session_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_legal_analyses_doc ON legal_analyses (doc_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_chats_session ON chats (session_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_messages_chat ON chat_messages (chat_id)")
        conn.commit()
