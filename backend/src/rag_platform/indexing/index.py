from __future__ import annotations

import math
from datetime import UTC, datetime
from threading import Lock
from uuid import UUID, uuid5
from weakref import WeakKeyDictionary

from qdrant_client import QdrantClient, models

from rag_platform.indexing.embeddings import EmbeddingResult

POINT_NAMESPACE = UUID("14d0ac7b-47e8-4ac3-9b66-f09cb4a53fc2")
VECTOR_NAME = "dense"
TEXT_FIELD = "text"
_verified_clients: WeakKeyDictionary[QdrantClient, str] = WeakKeyDictionary()
_verification_lock = Lock()


class IndexFailure(RuntimeError):
    code = "index_failed"


class IndexUnavailable(RuntimeError):
    code = "index_unavailable"


class IndexCapacity(RuntimeError):
    code = "index_capacity"


def tenant_filter(
    tenant_id: UUID,
    *,
    searchable: bool | None = None,
    document_id: UUID | None = None,
    version_id: UUID | None = None,
) -> models.Filter:
    """Build the only supported Qdrant filter; tenant scope is mandatory."""
    if not isinstance(tenant_id, UUID):
        raise ValueError("A tenant UUID is required.")
    must: list[models.Condition] = [
        models.FieldCondition(key="tenant_id", match=models.MatchValue(value=str(tenant_id)))
    ]
    if searchable is not None:
        must.append(
            models.FieldCondition(key="searchable", match=models.MatchValue(value=searchable))
        )
    if document_id is not None:
        must.append(
            models.FieldCondition(
                key="document_id", match=models.MatchValue(value=str(document_id))
            )
        )
    if version_id is not None:
        must.append(
            models.FieldCondition(key="version_id", match=models.MatchValue(value=str(version_id)))
        )
    return models.Filter(must=must)


def tenant_idf_params(tenant_id: UUID, *, searchable: bool = True) -> models.SearchParams:
    corpus = tenant_filter(tenant_id, searchable=searchable)
    return models.SearchParams(idf=models.IdfCorpusParams(corpus=corpus))


def point_id(version_id: UUID, chunk_index: int) -> UUID:
    if chunk_index < 0:
        raise ValueError("Chunk index must be non-negative.")
    return uuid5(POINT_NAMESPACE, f"{version_id}:{chunk_index}")


def collection_name(model_name: str, schema: int = 1) -> str:
    slug = model_name.lower().replace("/", "-").replace(".", "-")
    return f"chunks-{slug}-s{schema}"


def _expected_indexes() -> dict[
    str,
    models.PayloadSchemaType
    | models.KeywordIndexParams
    | models.TextIndexParams
    | models.BoolIndexParams,
]:
    return {
        "tenant_id": models.KeywordIndexParams(
            type=models.KeywordIndexType.KEYWORD, is_tenant=True
        ),
        "document_id": models.PayloadSchemaType.KEYWORD,
        "version_id": models.PayloadSchemaType.KEYWORD,
        "searchable": models.PayloadSchemaType.BOOL,
        TEXT_FIELD: models.TextIndexParams(
            type=models.TextIndexType.TEXT,
            tokenizer=models.TokenizerType.WORD,
            lowercase=True,
            stopwords=models.StopwordsSet(languages=[models.Language.ENGLISH]),
            stemmer=models.SnowballParams(
                type=models.Snowball.SNOWBALL, language=models.SnowballLanguage.ENGLISH
            ),
            scoring=models.TextScoringParams(type=models.TextScoringType.BM25),
        ),
    }


def ensure_collection(
    client: QdrantClient,
    *,
    name: str,
    alias: str | None,
    dimension: int,
    timeout: int = 15,
) -> None:
    if dimension <= 0 or not name or (alias is not None and not alias):
        raise IndexFailure()
    if not client.collection_exists(name):
        client.create_collection(
            name,
            vectors_config={
                VECTOR_NAME: models.VectorParams(size=dimension, distance=models.Distance.COSINE)
            },
            timeout=timeout,
        )
    info = client.get_collection(name)
    vectors = info.config.params.vectors
    if not isinstance(vectors, dict) or set(vectors) != {VECTOR_NAME}:
        raise IndexFailure()
    vector = vectors[VECTOR_NAME]
    if vector.size != dimension or vector.distance != models.Distance.COSINE:
        raise IndexFailure()
    for field, schema in _expected_indexes().items():
        client.create_payload_index(name, field, schema, wait=True, timeout=timeout)
    payload_schema = client.get_collection(name).payload_schema
    expected_fields = set(_expected_indexes())
    if set(payload_schema) != expected_fields:
        raise IndexFailure()
    if alias is not None:
        aliases = {item.alias_name: item.collection_name for item in client.get_aliases().aliases}
        if alias not in aliases:
            client.update_collection_aliases(
                [
                    models.CreateAliasOperation(
                        create_alias=models.CreateAlias(collection_name=name, alias_name=alias)
                    )
                ],
                timeout=timeout,
            )
        elif aliases[alias] != name:
            raise IndexFailure()


def switch_alias(client: QdrantClient, alias: str, collection: str, *, timeout: int = 15) -> None:
    if not client.collection_exists(collection):
        raise IndexFailure()
    aliases = {item.alias_name for item in client.get_aliases().aliases}
    operations: list[models.CreateAliasOperation | models.DeleteAliasOperation] = []
    if alias in aliases:
        operations.append(
            models.DeleteAliasOperation(delete_alias=models.DeleteAlias(alias_name=alias))
        )
    operations.append(
        models.CreateAliasOperation(
            create_alias=models.CreateAlias(collection_name=collection, alias_name=alias)
        )
    )
    client.update_collection_aliases(operations, timeout=timeout)


def verify_server_capability(client: QdrantClient, *, timeout: int = 15) -> str:
    """Check version once per process and require the Qdrant 1.20 BM25 feature line."""
    with _verification_lock:
        cached = _verified_clients.get(client)
        if cached is not None:
            return cached
    try:
        version = str(client.info().version)
        parts = tuple(int(part) for part in version.split(".")[:2])
    except Exception:
        raise IndexUnavailable() from None
    if len(parts) != 2 or parts < (1, 20):
        raise IndexFailure()
    del timeout
    with _verification_lock:
        _verified_clients[client] = version
    return version


def check_capacity(client: QdrantClient, collection: str, maximum: int, incoming: int) -> None:
    if maximum <= 0 or incoming < 0:
        raise ValueError("Capacity values are invalid.")
    info = client.get_collection(collection)
    current = info.points_count or 0
    if current + incoming > maximum:
        raise IndexCapacity()


def upsert_chunks(
    client: QdrantClient,
    *,
    collection: str,
    tenant_id: UUID,
    document_id: UUID,
    version_id: UUID,
    chunk_ids: list[UUID],
    chunk_indexes: list[int],
    texts: list[str],
    embeddings: EmbeddingResult,
    batch_size: int,
    timeout: int = 15,
) -> None:
    if not (len(chunk_ids) == len(chunk_indexes) == len(texts) == len(embeddings.vectors)):
        raise IndexFailure()
    if any(
        len(vector) != embeddings.dimension or any(not math.isfinite(value) for value in vector)
        for vector in embeddings.vectors
    ):
        raise IndexFailure()
    now = datetime.now(UTC).isoformat()
    for start in range(0, len(texts), batch_size):
        points = [
            models.PointStruct(
                id=point_id(version_id, chunk_indexes[index]),
                vector={VECTOR_NAME: embeddings.vectors[index]},
                payload={
                    "tenant_id": str(tenant_id),
                    "document_id": str(document_id),
                    "version_id": str(version_id),
                    "chunk_id": str(chunk_ids[index]),
                    "chunk_index": chunk_indexes[index],
                    "searchable": False,
                    "indexed_at": now,
                    TEXT_FIELD: texts[index],
                },
            )
            for index in range(start, min(start + batch_size, len(texts)))
        ]
        client.upsert(collection, points, wait=True, timeout=timeout)


def count_version(client: QdrantClient, collection: str, tenant_id: UUID, version_id: UUID) -> int:
    result = client.count(collection, count_filter=tenant_filter(tenant_id, version_id=version_id))
    return result.count


def set_version_searchable(
    client: QdrantClient,
    collection: str,
    tenant_id: UUID,
    version_id: UUID,
    searchable: bool,
) -> None:
    client.set_payload(
        collection,
        {"searchable": searchable},
        points=tenant_filter(tenant_id, version_id=version_id),
        wait=True,
    )


def delete_version(
    client: QdrantClient, collection: str, tenant_id: UUID, version_id: UUID
) -> None:
    client.delete(
        collection_name=collection,
        points_selector=tenant_filter(tenant_id, version_id=version_id),
        wait=True,
    )


def delete_document(
    client: QdrantClient, collection: str, tenant_id: UUID, document_id: UUID
) -> None:
    client.delete(
        collection_name=collection,
        points_selector=tenant_filter(tenant_id, document_id=document_id),
        wait=True,
    )
