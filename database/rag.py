"""MongoDB Atlas Vector Search RAG (Python port of retrievalQuery)."""

from __future__ import annotations

import os
import re
from functools import lru_cache
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from dotenv import load_dotenv
from langchain_mongodb import MongoDBAtlasVectorSearch
from langchain_openai import OpenAIEmbeddings

from database.mongo import CLIENT_ID, MONGO_DB_NAME, MONGO_URI, get_db, serialize_doc

load_dotenv()

VECTOR_INDEX_NAME = os.getenv("MONGO_VECTOR_INDEX", "vector_index")
TEXT_KEY = os.getenv("MONGO_TEXT_KEY", "enrich_text")
EMBEDDING_KEY = os.getenv("MONGO_EMBEDDING_KEY", "embeddings")
EMBEDDING_MODEL = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
DEFAULT_K = int(os.getenv("RAG_TOP_K", "3"))

ALLOWED_COLLECTIONS = {
    "properties",
    "rooms",
    "experiences",
    "eventspaces",
}


@lru_cache(maxsize=1)
def _embeddings() -> OpenAIEmbeddings:
    return OpenAIEmbeddings(model=EMBEDDING_MODEL)


def _as_object_id(value: str) -> ObjectId | str:
    try:
        return ObjectId(str(value))
    except (InvalidId, TypeError):
        return str(value)


def _client_filter() -> dict[str, Any]:
    if not CLIENT_ID:
        return {}
    oid = _as_object_id(CLIENT_ID)
    return {"client_id": {"$in": [oid, str(CLIENT_ID)]}}


def _vector_store(collection_name: str) -> MongoDBAtlasVectorSearch:
    if not MONGO_URI:
        raise RuntimeError("MONGO_URI is not configured.")
    if collection_name not in ALLOWED_COLLECTIONS:
        raise ValueError(
            f"Unsupported collection '{collection_name}'. "
            f"Allowed: {sorted(ALLOWED_COLLECTIONS)}"
        )

    return MongoDBAtlasVectorSearch.from_connection_string(
        connection_string=MONGO_URI,
        namespace=f"{MONGO_DB_NAME}.{collection_name}",
        embedding=_embeddings(),
        index_name=VECTOR_INDEX_NAME,
        text_key=TEXT_KEY,
        embedding_key=EMBEDDING_KEY,
    )


def _format_result(doc: Any, collection_name: str) -> dict[str, Any]:
    meta = getattr(doc, "metadata", None) or {}
    page = getattr(doc, "page_content", "") or ""

    item: dict[str, Any] = {
        "collection": collection_name,
        "property_name": meta.get("property_name"),
        "description": meta.get("description") or page[:500],
        "city": meta.get("city"),
        "state": meta.get("state"),
        "source_text": page[:800] if page else None,
        "retrieval": "vector",
    }

    for key in (
        "room_name",
        "room_type",
        "experience_name",
        "experience_category",
        "venue_name",
        "full_address",
        "bed_type",
        "view",
        "max_guests",
        "booking_url",
    ):
        if meta.get(key) is not None:
            item[key] = meta.get(key)

    if meta.get("_id") is not None:
        item["id"] = str(meta.get("_id"))

    return {k: v for k, v in item.items() if v is not None and v != ""}


def _format_mongo_doc(doc: dict[str, Any], collection_name: str) -> dict[str, Any]:
    data = serialize_doc(doc) or {}
    page = data.get(TEXT_KEY) or data.get("description") or ""
    item = {
        "collection": collection_name,
        "id": data.get("id") or data.get("_id"),
        "property_name": data.get("property_name"),
        "description": (data.get("description") or page)[:500],
        "city": data.get("city"),
        "state": data.get("state"),
        "source_text": str(page)[:800] if page else None,
        "room_name": data.get("room_name"),
        "room_type": data.get("room_type"),
        "experience_name": data.get("experience_name"),
        "experience_category": data.get("experience_category"),
        "venue_name": data.get("venue_name"),
        "bed_type": data.get("bed_type"),
        "view": data.get("view"),
        "max_guests": data.get("max_guests"),
        "booking_url": data.get("booking_url"),
        "retrieval": "text_fallback",
    }
    return {k: v for k, v in item.items() if v is not None and v != ""}


def _text_fallback(query: str, collection_name: str, k: int) -> list[dict[str, Any]]:
    """Fallback when Atlas vector index is missing on a collection."""
    db = get_db()
    tokens = [t for t in re.split(r"\W+", query.lower()) if len(t) >= 3][:5]
    if not tokens:
        tokens = [query.strip()]

    or_clauses: list[dict[str, Any]] = []
    for token in tokens:
        rx = {"$regex": re.escape(token), "$options": "i"}
        or_clauses.extend(
            [
                {"enrich_text": rx},
                {"description": rx},
                {"property_name": rx},
                {"room_name": rx},
                {"experience_name": rx},
                {"venue_name": rx},
                {"city": rx},
            ]
        )

    mongo_query: dict[str, Any] = {**_client_filter()}
    if or_clauses:
        mongo_query["$or"] = or_clauses

    docs = list(db[collection_name].find(mongo_query, {"embeddings": 0}).limit(k))
    return [_format_mongo_doc(d, collection_name) for d in docs]


def _has_vector_index(collection_name: str) -> bool:
    try:
        indexes = list(get_db()[collection_name].list_search_indexes())
        return any(idx.get("name") == VECTOR_INDEX_NAME for idx in indexes)
    except Exception:
        return False


def retrieval_query(
    query: str,
    collection_name: str = "properties",
    *,
    k: int | None = None,
) -> list[dict[str, Any]]:
    """
    Python equivalent of:

        export async function retrievalQuery(query, collectionName = "properties")

    Uses MongoDB Atlas Vector Search over enrich_text / embeddings.
    Falls back to text search if the collection has no vector_index.
    """
    query = (query or "").strip()
    if not query:
        return []

    collection_name = (collection_name or "properties").strip().lower()
    if collection_name not in ALLOWED_COLLECTIONS:
        raise ValueError(
            f"Unsupported collection '{collection_name}'. "
            f"Allowed: {sorted(ALLOWED_COLLECTIONS)}"
        )

    top_k = max(1, min(k or DEFAULT_K, 5))

    if _has_vector_index(collection_name):
        store = _vector_store(collection_name)
        retriever = store.as_retriever(
            search_type="similarity",
            search_kwargs={"k": top_k},
        )
        results = retriever.invoke(query)
        formatted = [_format_result(doc, collection_name) for doc in results]
        if formatted:
            return formatted

    return _text_fallback(query, collection_name, top_k)


def rag_ready() -> bool:
    if not MONGO_URI:
        return False
    try:
        _embeddings()
        return True
    except Exception:
        return False
