import logging

from core.config import settings
from services.embedding.service import generate_query_embedding
from services.vector.qdrant import search_similar_chunks_in_qdrant

logger = logging.getLogger(__name__)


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


def retrieve_relevant_chunks(query_text: str, documents: list[dict]) -> list[dict]:
    """
    Soruyu her belge grubunun kendi modeliyle vektöre çevirir, kendi koleksiyonunda arar;
    sonuçlari sira tabanli birleştirip en fazla TOP_K_CHUNKS chunk döndürür.
    """
    fused_chunks: list[tuple[float, dict]] = []

    for (embedding_model, collection_name), doc_ids in group_documents_by_embedding(documents).items():
        query_vector: list[float] = generate_query_embedding(query_text, embedding_model)
        group_results: list[dict] = search_similar_chunks_in_qdrant(
            collection_name=collection_name,
            doc_ids=doc_ids,
            query_vector=query_vector,
        )
        for rank, chunk in enumerate(group_results, start=1):
            fused_chunks.append((1 / (settings.RRF_K + rank), chunk))

    fused_chunks.sort(key=lambda item: item[0], reverse=True)
    selected_chunks: list[dict] = [chunk for _, chunk in fused_chunks[:settings.TOP_K_CHUNKS]]
    logger.info(
        "Retrieval (doc_id, sayfa, skor): "
        f"{[(c['doc_id'][:8], c['page_number'], round(c['score'], 3)) for c in selected_chunks]}"
    )
    return selected_chunks
