"""
sessions tablosunun sorguları. Zaman karşılaştırmaları SQLite içinde (UTC) yapılır;
Python'un yerel saati kullanılmaz.
"""
from db.connection import get_db_connection


def create_session(session_id: str) -> None:
    """Yeni oturum kaydı açar; kimlik zaten varsa dokunmaz."""
    with get_db_connection() as conn:
        conn.execute("INSERT OR IGNORE INTO sessions (session_id) VALUES (?)", (session_id,))
        conn.commit()


def get_session_idle_seconds(session_id: str) -> int | None:
    """Oturumun son etkinliğinden bu yana geçen saniyeyi döndürür; oturum yoksa None."""
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT CAST(strftime('%s', 'now') AS INTEGER) - CAST(strftime('%s', last_seen_at) AS INTEGER) AS idle
            FROM sessions WHERE session_id = ?
            """,
            (session_id,)
        ).fetchone()
        return row["idle"] if row else None


def touch_session(session_id: str) -> None:
    """Oturumun son etkinlik zamanını şimdi yapar."""
    with get_db_connection() as conn:
        conn.execute("UPDATE sessions SET last_seen_at = CURRENT_TIMESTAMP WHERE session_id = ?", (session_id,))
        conn.commit()


def get_expired_session_ids(ttl_seconds: int) -> list[str]:
    """Son etkinliğinden ttl_seconds'tan fazla zaman geçmiş oturumların kimliklerini döndürür."""
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT session_id FROM sessions WHERE last_seen_at <= datetime('now', ?)",
            (f"-{ttl_seconds} seconds",)
        ).fetchall()
        return [row["session_id"] for row in rows]


def delete_session(session_id: str) -> None:
    """
    Oturumun hukuk analizlerini, sohbetlerini (mesajlar zincirleme silinir) ve oturum kaydını tek işlemde siler.
    Oturumun belgesi kaldıysa yabancı anahtar hatası verir ve hiçbir şey silinmez.
    """
    with get_db_connection() as conn:
        conn.execute("DELETE FROM legal_analyses WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM chats WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
        conn.commit()
