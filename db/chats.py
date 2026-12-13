"""chats ve chat_messages tablolarının sorguları."""
import json
import sqlite3

from db.connection import get_db_connection
from db.legal import release_analysis_of_chat


def get_chat(chat_id: str, session_id: str) -> dict | None:
    """
    Oturumun verilen chat_id'li sohbet kaydını döndürür. Sohbet yoksa ya da başka oturumunsa None döner.
    doc_ids_json ham metin olarak gelir.
    """
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT chat_id, doc_ids_json, mode, cumulative_summary, updated_at FROM chats "
            "WHERE chat_id = ? AND session_id = ?",
            (chat_id, session_id)
        ).fetchone()
        return dict(row) if row else None


def list_chats(session_id: str, limit: int) -> list[dict]:
    """
    Oturumun sohbetlerini son etkinliğe göre en yeni üstte döndürür. Her öğe: chat_id, doc_ids_json (ham metin), mode,
    updated_at, title (sohbetin ilk kullanıcı mesajı) ve message_count.
    """
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                c.chat_id,
                c.doc_ids_json,
                c.mode,
                c.updated_at,
                (SELECT m.content FROM chat_messages m
                 WHERE m.chat_id = c.chat_id AND m.role = 'user' ORDER BY m.id LIMIT 1) AS title,
                (SELECT COUNT(*) FROM chat_messages m WHERE m.chat_id = c.chat_id) AS message_count
            FROM chats c
            WHERE c.session_id = ?
            ORDER BY c.updated_at DESC, c.rowid DESC
            LIMIT ?
            """,
            (session_id, limit)
        ).fetchall()
        return [dict(row) for row in rows]


def save_chat_exchange(
        chat_id: str,
        session_id: str,
        doc_ids: list[str],
        mode: str,
        user_message: str,
        assistant_content: str,
        references: dict,
) -> None:
    """
    Bir soru-cevap çiftini tek işlemde kaydeder: sohbet yoksa oluşturur (mode yalnızca
    oluşturulurken yazılır), varsa doc_ids_json ve updated_at'i günceller; sonra kullanıcı
    ve asistan mesajlarını ekler. Hata olursa hiçbir şey kaydedilmez.
    """
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO chats (chat_id, session_id, doc_ids_json, mode)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(chat_id)
            DO UPDATE SET doc_ids_json = excluded.doc_ids_json, updated_at = CURRENT_TIMESTAMP
            """,
            (chat_id, session_id, json.dumps(doc_ids), mode)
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


def delete_chat_record(chat_id: str, session_id: str) -> bool:
    """
    Oturumun sohbetini mesajları ve (hukuk sohbetiyse) analiziyle tek işlemde siler; hazır analiz, aynı belgenin başka
    hukuk sohbeti varsa ona devredilir ve kalır. Sohbet yoksa ya da başka oturumunsa False döner.
    """
    with get_db_connection() as conn:
        cursor = conn.execute("DELETE FROM chats WHERE chat_id = ? AND session_id = ?", (chat_id, session_id))
        if cursor.rowcount:
            release_analysis_of_chat(conn, chat_id, session_id)
        conn.commit()
        return cursor.rowcount > 0


def get_recent_messages(chat_id: str, limit: int) -> list[dict]:
    """
    Sohbetin son limit mesajını eskiden yeniye sıralı döndürür. Her öğe
    {"role", "content", "references"} biçimindedir; references sözlük olarak gelir.
    """
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT role, content, references_json FROM chat_messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
            (chat_id, limit)
        ).fetchall()

    return [_to_message(row) for row in reversed(rows)]


def get_unsummarized_messages(chat_id: str, limit: int | None = None) -> list[dict]:
    """
    Sohbetin henüz özete katılmamış mesajlarını eskiden yeniye döndürür; limit verilirse en yeni limit
    tanesini. Öğeler get_recent_messages biçimindedir ve ayrıca "id" taşır.
    """
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT id, role, content, references_json FROM chat_messages "
            "WHERE chat_id = ? AND is_summarized = 0 ORDER BY id DESC LIMIT ?",
            (chat_id, -1 if limit is None else limit)   # -1: SQLite'ta sınırsız
        ).fetchall()

    return [{"id": row["id"], **_to_message(row)} for row in reversed(rows)]


def get_chat_summary(chat_id: str) -> str:
    """Sohbetin eski mesajlarının özetini döndürür; sohbet ya da özet yoksa boş metin."""
    with get_db_connection() as conn:
        row = conn.execute("SELECT cumulative_summary FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
    return (row["cumulative_summary"] or "") if row else ""


def save_summary_and_mark_messages(chat_id: str, summary: str, last_message_id: int) -> bool:
    """
    Tek işlemde last_message_id'ye kadarki mesajları özetlenmiş işaretler ve sohbetin özetini değiştirir.
    İşaretlenecek mesaj kalmadıysa (sohbet silinmiş ya da başka bir iş özetlemiş) hiçbir şey yazmadan
    False döner.
    """
    with get_db_connection() as conn:
        marked = conn.execute(
            "UPDATE chat_messages SET is_summarized = 1 WHERE chat_id = ? AND id <= ? AND is_summarized = 0",
            (chat_id, last_message_id)
        ).rowcount
        if not marked:
            return False
        conn.execute("UPDATE chats SET cumulative_summary = ? WHERE chat_id = ?", (summary, chat_id))
        conn.commit()
    return True


def _to_message(row: sqlite3.Row) -> dict:
    """chat_messages satırını {"role", "content", "references"} sözlüğüne çevirir."""
    return {"role": row["role"], "content": row["content"], "references": json.loads(row["references_json"])}
