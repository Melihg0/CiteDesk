from qdrant_client import QdrantClient
from qdrant_client.http.models import Distance, VectorParams, PayloadSchemaType
from core.config import settings
import logging

logger = logging.getLogger(__name__)

qdrant_client = QdrantClient(
    url=settings.QDRANT_URL,
    api_key=settings.QDRANT_API_KEY,
    timeout=settings.QDRANT_TIMEOUT_SECONDS,
    prefer_grpc=False,
    check_compatibility=False
)

def init_qdrant():
    try:
        for model_info in settings.EMBEDDING_MODELS.values():
            coll_name = model_info["collection"]
            if not qdrant_client.collection_exists(coll_name):
                qdrant_client.create_collection(
                    collection_name=coll_name,
                    vectors_config=VectorParams(
                        size=model_info["dimension"],
                        distance=Distance.COSINE
                    ),
                )
                qdrant_client.create_payload_index(
                    collection_name=coll_name,
                    field_name="doc_id",
                    field_schema=PayloadSchemaType.KEYWORD
                )
                qdrant_client.create_payload_index(
                    collection_name=coll_name,
                    field_name="page_number",
                    field_schema=PayloadSchemaType.INTEGER
                )
    except Exception as e:
        # Qdrant Cloud'a o an ulaşılamazsa sunucunun çökmesini engeller
                logger.error(f"Qdrant baslatilirken baglanti hatasi olustu: {e}")