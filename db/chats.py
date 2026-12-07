"""chats ve chat_messages tablolarının sorguları."""
import json

from db.connection import get_db_connection


def get_chat(chat_id: str) -> dict | None:
    """
    Verilen chat_id'nin sohbet kaydını döndürür. Sohbet yoksa None döner.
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
    Bir soru-cevap çiftini tek işlemde kaydeder: sohbet yoksa oluşturur (mode yalnızca
    oluşturulurken yazılır), varsa doc_ids_json ve updated_at'i günceller; sonra kullanıcı
    ve asistan mesajlarını ekler. Hata olursa hiçbir şey kaydedilmez.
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
    Sohbetin son limit mesajını eskiden yeniye sıralı döndürür. Her öğe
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
