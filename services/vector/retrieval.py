"""
Soru → ilgili chunk'lar: belge gruplarında vektör araması (belge başına) ve kelime araması, sıra tabanlı birleştirme (RRF).
"""
import logging

from core.config import settings
from core.errors import DailyQuotaExceededError, EmbeddingQuotaExhaustedError, EmbeddingRateLimitError
from services.embedding.service import generate_query_embedding
from services.vector.keyword import keyword_search
from services.vector.qdrant import search_chunks_per_document

logger = logging.getLogger(__name__)

# Sorgu embedding'inin bu hataları kota/bütçe tükenmesidir: o grupta yalnızca kelime aramasıyla devam edilir
QUERY_QUOTA_ERRORS: tuple[type[Exception], ...] = (
    EmbeddingQuotaExhaustedError, EmbeddingRateLimitError, DailyQuotaExceededError
)


def group_documents_by_embedding(documents: list[dict]) -> dict[tuple[str, str], list[str]]:
    """
    SQLite belge kayitlarini alir; (embedding_model, qdrant_collection) ikilisine göre
    gruplar ve her ikili için o gruba ait doc_id listesini döndürür.
    """
    groups: dict[tuple[str, str], list[str]] = {}
    for doc in documents:
        group_key: tuple[str, str] = (doc["embedding_model"], doc["qdrant_collection"])
        groups.setdefault(group_key, []).append(doc["doc_id"])
    return groups


def retrieve_relevant_chunks(query_text: str, documents: list[dict], limit: int | None = None) -> list[dict]:
    """
    Soruyu her belge grubunun kendi modeliyle vektöre çevirip gruptaki her belgede ayrı arar, aynı soruyu kelime
    aramasıyla (FTS5) da arar; sıralı listeleri RRF ile birleştirip en fazla limit (verilmezse TOP_K_CHUNKS) chunk
    döndürür. Bir grubun en iyi skoruna CHUNK_SHARE_SCORE_MARGIN kadar yakın belgelerin en iyi chunk'ı, böyle en az iki
    belge varsa önce alınır (çok belgeli soruda her ilgili belge temsil edilsin); skorlar yalnızca aynı embedding
    modelinde karşılaştırılır.
    Sorgu embedding'inin kotası/bütçesi tükenmişse o grupta yalnızca kelime araması kullanılır; hiçbir şey
    bulunamazsa embedding hatası fırlatılır (cevap "bulunamadı" sanılmasın). Chunk'larda vektörden gelenlerde "score"
    (cosine), kelime aramasından gelenlerde "bm25" alanı vardır.
    """
    limit = limit or settings.TOP_K_CHUNKS
    ranked_lists: list[list[dict]] = []
    reserved: list[dict] = []
    quota_error: Exception | None = None
    for (embedding_model, collection_name), doc_ids in group_documents_by_embedding(documents).items():
        try:
            query_vector: list[float] = generate_query_embedding(query_text, embedding_model)
        except QUERY_QUOTA_ERRORS as error:
            logger.warning(f"Sorgu embedding'i yapılamadı ({embedding_model}), bu belgelerde yalnızca kelime araması: {error!r}")
            quota_error = error
            continue
        group_ranked, group_reserved = order_group_results(
            search_chunks_per_document(collection_name, doc_ids, query_vector, limit), limit
        )
        ranked_lists.append(group_ranked)
        reserved += group_reserved
    ranked_lists.append(keyword_search(query_text, [doc["doc_id"] for doc in documents], limit))

    selected: list[dict] = select_chunks(fuse_ranked_lists(ranked_lists), reserved, limit)
    if not selected and quota_error is not None:
        raise quota_error
    logger.info(
        "Retrieval (doc_id, sayfa, cosine, kelime): "
        f"{[(c['doc_id'][:8], c['page_number'], _rounded(c.get('score')), 'bm25' in c) for c in selected]}"
    )
    return selected


def order_group_results(per_document: dict[str, list[dict]], limit: int) -> tuple[list[dict], list[dict]]:
    """
    Bir embedding grubunun belge başına sonuçlarını tek sıralı listeye çevirir. Grubun en iyi skoruna
    CHUNK_SHARE_SCORE_MARGIN kadar yakın belgelerin en iyi chunk'ları (en fazla limit, skora göre) başa, kalanlar
    skora göre arkaya konur. (sıralı liste, öne alınan chunk'lar) döndürür.
    """
    best: list[dict] = [chunks[0] for chunks in per_document.values() if chunks]
    if not best:
        return [], []
    top_score: float = max(chunk["score"] for chunk in best)
    reserved: list[dict] = sorted(
        (chunk for chunk in best if chunk["score"] >= top_score - settings.CHUNK_SHARE_SCORE_MARGIN),
        key=lambda chunk: chunk["score"], reverse=True,
    )[:limit]
    reserved_keys: set[tuple] = {chunk_key(chunk) for chunk in reserved}
    rest: list[dict] = sorted(
        (chunk for chunks in per_document.values() for chunk in chunks if chunk_key(chunk) not in reserved_keys),
        key=lambda chunk: chunk["score"], reverse=True,
    )
    return reserved + rest, reserved


def fuse_ranked_lists(ranked_lists: list[list[dict]]) -> list[dict]:
    """
    Sıralı listeleri Reciprocal Rank Fusion ile birleştirir (puan = Σ 1 / (RRF_K + sıra)). Birden çok listede geçen
    chunk bir kez alınır, puanları toplanır ve alanları birleşir (ör. hem "score" hem "bm25"). Puana göre sıralar.
    """
    merged: dict[tuple, dict] = {}
    points: dict[tuple, float] = {}
    for ranked in ranked_lists:
        for rank, chunk in enumerate(ranked, start=1):
            key: tuple = chunk_key(chunk)
            merged[key] = {**chunk, **merged.get(key, {})}
            points[key] = points.get(key, 0.0) + 1 / (settings.RRF_K + rank)
    return sorted(merged.values(), key=lambda chunk: points[chunk_key(chunk)], reverse=True)


def select_chunks(fused: list[dict], reserved: list[dict], limit: int) -> list[dict]:
    """
    Önce öne alınan chunk'lar (birleşik sırayla, en fazla limit), sonra kalanlar birleşik sırayla; en fazla limit.
    Öne alma yalnızca en az iki belge öne alındıysa yapılır: tek belgede en iyi vektör sonucunu başa koymak, kelime
    aramasının daha iyi bulduğu chunk'ı geriye iterdi.
    """
    reserved_keys: set[tuple] = {chunk_key(chunk) for chunk in reserved} if len(reserved) > 1 else set()
    first: list[dict] = [chunk for chunk in fused if chunk_key(chunk) in reserved_keys][:limit]
    rest: list[dict] = [chunk for chunk in fused if chunk_key(chunk) not in reserved_keys]
    return (first + rest)[:limit]


def chunk_key(chunk: dict) -> tuple:
    """Aynı chunk'ı farklı aramalarda tanıyan anahtar: (doc_id, chunk_index); chunk_index yoksa metin."""
    index: int | None = chunk.get("chunk_index")
    return chunk["doc_id"], index if index is not None else chunk["text"]


def _rounded(score: float | None) -> float | None:
    """Log için skoru 3 basamağa yuvarlar."""
    return None if score is None else round(score, 3)
