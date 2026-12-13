"""legal_analyses tablosunun sorguları. Analiz, kendisiyle birlikte açılan hukuk sohbetine (chats.mode = 'legal') bağlıdır."""
import json
import sqlite3

from core.config import settings
from db.connection import get_db_connection


def create_legal_chat(chat_id: str, session_id: str, doc_id: str, language: str) -> None:
    """Hukuk sohbetini (mesajsız) ve 'processing' durumundaki analiz kaydını tek işlemde açar."""
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO chats (chat_id, session_id, doc_ids_json, mode) VALUES (?, ?, ?, 'legal')",
            (chat_id, session_id, json.dumps([doc_id]))
        )
        conn.execute(
            "INSERT INTO legal_analyses (chat_id, session_id, doc_id, status, language) VALUES (?, ?, ?, ?, ?)",
            (chat_id, session_id, doc_id, settings.DOC_STATUS_PROCESSING, language)
        )
        conn.commit()


_ANALYSIS_COLUMNS: str = "chat_id, doc_id, status, language, partial, result_json, model, error_message"


def get_legal_analysis(chat_id: str, session_id: str, doc_id: str | None = None) -> dict | None:
    """
    Oturumun hukuk sohbetinin analiz kaydını döndürür; yoksa ya da başka oturumunsa None. Önce sohbetin kendi analizi
    aranır (başarısız analizin sohbeti kendi hatasını gösterir); yoksa sohbet aynı analizle açılmış sonraki bir sohbettir:
    sohbetin belgesinin (verilmediyse sohbet kaydından) en yeni hazır ya da işlenen analizi döner. result_json ham metindir.
    """
    with get_db_connection() as conn:
        row = conn.execute(
            f"SELECT {_ANALYSIS_COLUMNS} FROM legal_analyses WHERE chat_id = ? AND session_id = ?", (chat_id, session_id)
        ).fetchone()
        if row is None and doc_id is None:
            chat = conn.execute(
                "SELECT doc_ids_json FROM chats WHERE chat_id = ? AND session_id = ? AND mode = 'legal'", (chat_id, session_id)
            ).fetchone()
            doc_ids: list[str] = json.loads(chat["doc_ids_json"]) if chat else []
            doc_id = doc_ids[0] if len(doc_ids) == 1 else None
        if row is None and doc_id is not None:
            row = _find_active_analysis(conn, session_id, doc_id)
        return dict(row) if row else None


def find_active_analysis(session_id: str, doc_id: str) -> dict | None:
    """Oturumun belgesi için en yeni hazır ya da işlenen analizi döndürür (başarısız olanlar sayılmaz); yoksa None."""
    with get_db_connection() as conn:
        row = _find_active_analysis(conn, session_id, doc_id)
        return dict(row) if row else None


def _find_active_analysis(conn: sqlite3.Connection, session_id: str, doc_id: str) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT {_ANALYSIS_COLUMNS} FROM legal_analyses WHERE session_id = ? AND doc_id = ? AND status IN (?, ?) "
        "ORDER BY rowid DESC LIMIT 1",
        (session_id, doc_id, settings.DOC_STATUS_READY, settings.DOC_STATUS_PROCESSING)
    ).fetchone()


def release_analysis_of_chat(conn: sqlite3.Connection, chat_id: str, session_id: str) -> None:
    """
    Silinen hukuk sohbetinin analizini aynı işlemde (conn) ele alır. Hazır analiz, aynı belge için açılmış ve kendi analizi
    olmayan en yeni hukuk sohbetine devredilir (analiz, sohbetlerden biri kaldıkça durur); böyle bir sohbet yoksa, ya da
    analiz hazır değilse (işleniyor, başarısız), silinir.
    """
    analysis = conn.execute(
        "SELECT doc_id, status FROM legal_analyses WHERE chat_id = ?", (chat_id,)
    ).fetchone()
    if analysis is None:
        return
    heir = None
    if analysis["status"] == settings.DOC_STATUS_READY:
        heir = conn.execute(
            "SELECT chat_id FROM chats WHERE session_id = ? AND mode = 'legal' AND doc_ids_json = ? AND chat_id != ? "
            "AND chat_id NOT IN (SELECT chat_id FROM legal_analyses) ORDER BY rowid DESC LIMIT 1",
            (session_id, json.dumps([analysis["doc_id"]]), chat_id)
        ).fetchone()
    if heir is None:
        conn.execute("DELETE FROM legal_analyses WHERE chat_id = ?", (chat_id,))
    else:
        conn.execute("UPDATE legal_analyses SET chat_id = ? WHERE chat_id = ?", (heir["chat_id"], chat_id))


def count_processing_analyses(session_id: str | None = None) -> int:
    """Sırada bekleyen ya da çalışan analiz sayısı; session_id verilirse yalnızca o oturumun."""
    query: str = "SELECT COUNT(*) FROM legal_analyses WHERE status = ?"
    params: tuple = (settings.DOC_STATUS_PROCESSING,)
    if session_id is not None:
        query += " AND session_id = ?"
        params += (session_id,)
    with get_db_connection() as conn:
        return conn.execute(query, params).fetchone()[0]


def is_legal_analysis_processing(chat_id: str) -> bool:
    """Analiz kaydı var ve hâlâ 'processing' durumundaysa True (sohbet ya da belge silinince kayıt da silinir)."""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM legal_analyses WHERE chat_id = ? AND status = ?", (chat_id, settings.DOC_STATUS_PROCESSING)
        ).fetchone()
        return row is not None


def finish_legal_analysis(chat_id: str, result: dict, partial: bool, model: str) -> bool:
    """
    Analizi 'ready' yapar ve sonucunu yazar. Kayıt artık 'processing' değilse (sohbet ya da belge silinmiş) hiçbir
    şey yazmadan False döner.
    """
    with get_db_connection() as conn:
        cursor = conn.execute(
            "UPDATE legal_analyses SET status = ?, result_json = ?, partial = ?, model = ? WHERE chat_id = ? AND status = ?",
            (settings.DOC_STATUS_READY, json.dumps(result, ensure_ascii=False), int(partial), model, chat_id,
             settings.DOC_STATUS_PROCESSING)
        )
        conn.commit()
        return cursor.rowcount > 0


def fail_legal_analysis(chat_id: str, error_message: str) -> bool:
    """Analizi 'failed' yapar (error_message saklama biçimindeki mesaj); kayıt 'processing' değilse False."""
    with get_db_connection() as conn:
        cursor = conn.execute(
            "UPDATE legal_analyses SET status = ?, error_message = ? WHERE chat_id = ? AND status = ?",
            (settings.DOC_STATUS_FAILED, error_message, chat_id, settings.DOC_STATUS_PROCESSING)
        )
        conn.commit()
        return cursor.rowcount > 0


def fail_stale_legal_analyses(error_message: str) -> int:
    """Sunucu açılışında 'processing'de kalan analizleri 'failed' yapar; sayısını döndürür."""
    with get_db_connection() as conn:
        cursor = conn.execute(
            "UPDATE legal_analyses SET status = ?, error_message = ? WHERE status = ?",
            (settings.DOC_STATUS_FAILED, error_message, settings.DOC_STATUS_PROCESSING)
        )
        conn.commit()
        return cursor.rowcount


def delete_legal_analyses_for_document(doc_id: str) -> None:
    """Belgenin bütün analizlerini siler (hukuk sohbetleri kalır, belgesiz sohbet gibi)."""
    with get_db_connection() as conn:
        conn.execute("DELETE FROM legal_analyses WHERE doc_id = ?", (doc_id,))
        conn.commit()
