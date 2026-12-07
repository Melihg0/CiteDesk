import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
from qdrant_client.common.client_exceptions import ResourceExhaustedResponse
from qdrant_client.http.exceptions import ApiException
from qdrant_client.http.models import MatchAny, PointStruct, Filter, FieldCondition

from core.config import settings
from core.errors import ServiceBusyError, VectorStoreError
from db.qdrant_db import qdrant_client


@contextmanager
def _translate_qdrant_errors() -> Iterator[None]:
    """Blok içindeki Qdrant hatalarini uygulama hatasina çevirir."""
    try:
        yield
    except ResourceExhaustedResponse as error:
        raise ServiceBusyError(f"Qdrant: {error!r}") from error
    except (ApiException, httpx.HTTPError) as error:
        raise VectorStoreError(f"Qdrant: {error!r}") from error


# =====================================================================
# 1. ADIM: METİN PARÇALARINI VE VEKTÖRLERİ QDRANT FORMATINA PAKETLEME
# =====================================================================
def _create_qdrant_points(
        doc_id: str,
        chunks: list[dict],
        vectors: list[list[float]]
) -> list[PointStruct]:
    """
    Hazir metin parçalarini (chunks) ve vektörleri eşleştirerek 
    Qdrant (PointStruct) formatinda etiketler.
    """
    points: list[PointStruct] = []

    # QDRANT NOKTALARINI OLUŞTURMA
    for chunk_item, vector in zip(chunks, vectors):
        points.append(
            PointStruct(
                id=str(uuid.uuid4()),
                vector=vector,
                payload={
                    "doc_id": doc_id,
                    "page_number": chunk_item["page_number"],
                    "chunk_index": chunk_item["chunk_index"],
                    "text": chunk_item["text"]
                }
            )
        )

    return points


# =====================================================================
# 2. ADIM: NOKTALARI DOĞRU QDRANT KOLEKSİYONUNA KAYDETME (UPSERT)
# =====================================================================
def save_document_to_qdrant(
        doc_id: str,
        chunks: list[dict],
        vectors: list[list[float]],
        used_model: str
) -> str:
    """
    Vektörlerin hangi modelle üretildiğine bakarak doğru Qdrant koleksiyonunu seçer,
    PointStruct paketlerini oluşturur ve Qdrant Cloud'a kaydeder.
    Geriye kaydedilen koleksiyonun adini döndürür.
    """
    target_collection: str = settings.EMBEDDING_MODELS[used_model]["collection"]

    points: list[PointStruct] = _create_qdrant_points(
        doc_id=doc_id,
        chunks=chunks,
        vectors=vectors
    )

    with _translate_qdrant_errors():
        qdrant_client.upsert(
            collection_name=target_collection,
            points=points
        )

    return target_collection

# =====================================================================
# 3. ADIM: SORU VEKTÖRÜNE EN YAKIN PARÇALARI QDRANT'TAN ÇEKME
# =====================================================================
def search_similar_chunks_in_qdrant(
       collection_name: str,
       doc_ids: list[str],
       query_vector: list[float],
) -> list[dict]:
    """
    Qdrant koleksiyonunda verilen doc_ids'ye ait en benzer chunkslari
    cosine distance kullanarak arar ve döndürür.
    """
    with _translate_qdrant_errors():
        response = qdrant_client.query_points(
            collection_name=collection_name,
            query=query_vector,
            query_filter=Filter(
                must=[ FieldCondition( key="doc_id", match=MatchAny(any=doc_ids) )]
            ),
            limit =settings.TOP_K_CHUNKS
        )
    results: list[dict] = []
    for point in response.points:
        results.append({
            "doc_id": point.payload["doc_id"],
            "page_number": point.payload["page_number"],
            "text": point.payload["text"],
            "score": point.score
        })
    return results
