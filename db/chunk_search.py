"""chunk_search (FTS5) tablosunun sorguları: belgelerin chunk'ları ve kelime araması."""
import json

from db.connection import get_db_connection


def save_search_chunks(doc_id: str, chunks: list[dict], search_texts: list[str]) -> None:
    """Belgenin chunk'larını, aranacak (normalleştirilmiş) metinleriyle birlikte tek işlemde yazar."""
    with get_db_connection() as conn:
        conn.executemany(
            """
            INSERT INTO chunk_search (search_text, doc_id, chunk_index, page_number, text, timeline_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    search_text, doc_id, chunk["chunk_index"], chunk["page_number"], chunk["text"],
                    json.dumps(chunk["timeline"]) if chunk.get("timeline") else None,
                )
                for chunk, search_text in zip(chunks, search_texts)
            ],
        )
        conn.commit()


def delete_search_chunks(doc_id: str) -> None:
    """Belgenin bütün chunk satırlarını siler."""
    with get_db_connection() as conn:
        conn.execute("DELETE FROM chunk_search WHERE doc_id = ?", (doc_id,))
        conn.commit()


def search_chunks(match_query: str, doc_ids: list[str], limit: int) -> list[dict]:
    """
    FTS5 sorgusuyla (match_query, sözdizimi kurulmuş olmalı) yalnızca doc_ids belgelerinde arar; BM25 sırasıyla
    (en iyi önce) en fazla limit chunk döndürür. Her chunk'ta "bm25" (küçük olan daha iyi) alanı vardır.
    """
    placeholders: str = ", ".join("?" for _ in doc_ids)
    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT doc_id, chunk_index, page_number, text, timeline_json, bm25(chunk_search) AS bm25
            FROM chunk_search
            WHERE chunk_search MATCH ? AND doc_id IN ({placeholders})
            ORDER BY bm25
            LIMIT ?
            """,
            (match_query, *doc_ids, limit),
        ).fetchall()
    return [_row_chunk(row) for row in rows]


def get_ordered_chunks(doc_ids: list[str]) -> list[dict]:
    """Belgelerin bütün chunk'larını belge belge (doc_ids sırasıyla), her belgede chunk_index sırasıyla döndürür."""
    placeholders: str = ", ".join("?" for _ in doc_ids)
    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT doc_id, chunk_index, page_number, text, timeline_json
            FROM chunk_search WHERE doc_id IN ({placeholders}) ORDER BY chunk_index
            """,
            tuple(doc_ids),
        ).fetchall()
    order: dict[str, int] = {doc_id: position for position, doc_id in enumerate(doc_ids)}
    return sorted((_row_chunk(row) for row in rows), key=lambda chunk: order[chunk["doc_id"]])


def _row_chunk(row) -> dict:
    """Tablo satırını chunk sözlüğüne çevirir (Qdrant'tan gelen chunk'la aynı alanlar)."""
    chunk: dict = {
        "doc_id": row["doc_id"],
        "chunk_index": row["chunk_index"],
        "page_number": row["page_number"],
        "text": row["text"],
        "timeline": json.loads(row["timeline_json"]) if row["timeline_json"] else None,
    }
    if "bm25" in row.keys():
        chunk["bm25"] = row["bm25"]
    return chunk
