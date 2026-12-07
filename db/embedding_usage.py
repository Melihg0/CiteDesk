"""embedding_usage tablosunun (model başına günlük metin sayacı) sorguları."""
from db.connection import get_db_connection


def get_embedding_usage(model_name: str, usage_date: str) -> int:
    """
    Verilen modelin o gün (ör. "2026-11-19") embedding için kullandığı toplam metin
    sayısını döndürür. Kayıt yoksa 0 döner.
    """
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT used_texts FROM embedding_usage WHERE model_name = ? AND usage_date = ?",
            (model_name, usage_date)
        ).fetchone()
        return row["used_texts"] if row else 0


def add_embedding_usage(model_name: str, usage_date: str, count: int) -> None:
    """
    Verilen modelin o günkü metin sayacına count ekler. Kayıt yoksa oluşturur;
    tek atomik komut olduğu için aynı anda iki yükleme olsa bile toplam doğru kalır.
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
