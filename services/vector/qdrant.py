import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
from qdrant_client.common.client_exceptions import ResourceExhaustedResponse
from qdrant_client.http.exceptions import ApiException
from qdrant_client.http.models import (
    FieldCondition, Filter, FilterSelector, MatchAny, MatchValue, PointStruct, QueryRequest
)

from core.config import settings
from core.deadline import require_time
from core.errors import ServiceBusyError, VectorStoreError
from db.qdrant_db import qdrant_client


@contextmanager
def _translate_qdrant_errors() -> Iterator[None]:
    """Blok içindeki Qdrant hatalarını uygulama hatasına çevirir."""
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
        payload: dict = {
            "doc_id": doc_id,
            "page_number": chunk_item["page_number"],
            "chunk_index": chunk_item["chunk_index"],
            "text": chunk_item["text"]
        }
        # YouTube chunk'larında her satırın saniyesi: alıntının tam saniyesi buradan bulunur
        if chunk_item.get("timeline"):
            payload["timeline"] = chunk_item["timeline"]
        points.append(PointStruct(id=str(uuid.uuid4()), vector=vector, payload=payload))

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

    # Büyük belgede tek istek birkaç MB olur; paketler halinde gönderilir
    batch_size: int = settings.QDRANT_UPSERT_BATCH_SIZE
    with _translate_qdrant_errors():
        for start in range(0, len(points), batch_size):
            qdrant_client.upsert(
                collection_name=target_collection,
                points=points[start:start + batch_size]
            )

    return target_collection


def delete_document_points(doc_id: str, collection_name: str | None) -> None:
    """
    Tek bir belgenin noktalarını siler. Koleksiyonu belli değilse (yarım kalmış ya da başarısız belge)
    bütün koleksiyonlarda yalnızca bu doc_id aranır. Boş doc_id reddedilir.
    """
    if not doc_id:
        # Filtresiz ya da boş filtreli silme bütün koleksiyonu hedefler
        raise ValueError("doc_id boş olamaz.")

    collections: list[str] = (
        [collection_name] if collection_name
        else [model["collection"] for model in settings.EMBEDDING_MODELS.values()]
    )
    doc_filter = Filter(must=[FieldCondition(key="doc_id", match=MatchAny(any=[doc_id]))])
    with _translate_qdrant_errors():
        for name in collections:
            qdrant_client.delete(collection_name=name, points_selector=FilterSelector(filter=doc_filter), wait=True)

def read_one_point_per_collection() -> None:
    """
    Her embedding koleksiyonundan bir noktanın yalnızca kimliğini okur; kümenin kullanılmadığı için
    askıya alınmasını önler. Hiçbir şey yazmaz.
    """
    with _translate_qdrant_errors():
        for model in settings.EMBEDDING_MODELS.values():
            qdrant_client.scroll(
                collection_name=model["collection"], limit=1, with_payload=False, with_vectors=False
            )


def get_document_chunks(doc_id: str, collection_name: str) -> list[dict]:
    """
    Belgenin bütün chunk'larını ({"doc_id", "chunk_index", "page_number", "text", "timeline"}) Qdrant'tan
    chunk_index sırasıyla döndürür (hukuk analizi belgenin tamamını okur). Vektörler okunmaz.
    """
    doc_filter = Filter(must=[FieldCondition(key="doc_id", match=MatchAny(any=[doc_id]))])
    chunks: list[dict] = []
    offset = None
    with _translate_qdrant_errors():
        while True:
            points, offset = qdrant_client.scroll(
                collection_name=collection_name, scroll_filter=doc_filter, limit=settings.QDRANT_SCROLL_PAGE_SIZE,
                offset=offset, with_payload=True, with_vectors=False,
            )
            chunks += [_payload_chunk(point.payload) for point in points]
            if offset is None:
                break
    return sorted(chunks, key=lambda chunk: chunk["chunk_index"])


def _payload_chunk(payload: dict) -> dict:
    """Qdrant noktasının payload'ını chunk sözlüğüne çevirir."""
    return {
        "doc_id": payload["doc_id"],
        "chunk_index": payload.get("chunk_index"),
        "page_number": payload["page_number"],
        "text": payload["text"],
        "timeline": payload.get("timeline"),
    }


# =====================================================================
# 3. ADIM: SORU VEKTÖRÜNE EN YAKIN PARÇALARI QDRANT'TAN ÇEKME
# =====================================================================
def search_chunks_per_document(
    collection_name: str,
    doc_ids: list[str],
    query_vector: list[float],
    limit: int,
) -> dict[str, list[dict]]:
    """
    Aynı sorgu vektörüyle koleksiyondaki her belgede ayrı arar (tek toplu istek, cosine). Her belge için en benzer
    en fazla limit chunk'ı skor sırasıyla döndürür: {doc_id: [chunk, ...]}; her chunk'ta "score" (cosine) vardır.
    Belge başına arama, çok belgeli sohbette chunk'ların hepsinin tek belgeden gelmesini önlemek içindir.
    """
    require_time(settings.QDRANT_TIMEOUT_SECONDS)
    requests: list[QueryRequest] = [
        QueryRequest(
            query=query_vector,
            filter=Filter(must=[FieldCondition(key="doc_id", match=MatchValue(value=doc_id))]),
            limit=limit,
            with_payload=True,
        )
        for doc_id in doc_ids
    ]
    with _translate_qdrant_errors():
        responses = qdrant_client.query_batch_points(collection_name=collection_name, requests=requests)
    return {
        doc_id: [{**_payload_chunk(point.payload), "score": point.score} for point in response.points]
        for doc_id, response in zip(doc_ids, responses)
    }
