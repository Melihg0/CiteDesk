"""llm_usage tablosunun (model başına günlük LLM istek sayacı) sorguları."""
from db.connection import get_db_connection


def get_llm_usage(model_name: str, usage_date: str) -> int:
    """Modelin o gün gönderdiği istek sayısını döndürür; kayıt yoksa 0."""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT used_requests FROM llm_usage WHERE model_name = ? AND usage_date = ?",
            (model_name, usage_date)
        ).fetchone()
        return row["used_requests"] if row else 0


def add_llm_usage(model_name: str, usage_date: str) -> None:
    """Modelin o günkü istek sayacını bir artırır; kayıt yoksa oluşturur."""
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO llm_usage (model_name, usage_date, used_requests)
            VALUES (?, ?, 1)
            ON CONFLICT(model_name, usage_date)
            DO UPDATE SET used_requests = used_requests + 1
            """,
            (model_name, usage_date)
        )
        conn.commit()
