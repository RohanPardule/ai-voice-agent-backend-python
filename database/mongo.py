"""MongoDB connection for Guest AI / Radisson catalog data."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.database import Database

load_dotenv()

MONGO_URI = os.getenv("MONGO_URI", "")
MONGO_DB_NAME = os.getenv("MONGO_DB_NAME", "guest_ai")
CLIENT_ID = os.getenv("RADISSON_CLIENT_ID", "6a3cca80132a14c465ea70be")


@lru_cache(maxsize=1)
def get_client() -> MongoClient:
    if not MONGO_URI:
        raise RuntimeError("MONGO_URI is not configured.")
    return MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)


def get_db() -> Database:
    return get_client()[MONGO_DB_NAME]


def mongo_ready() -> bool:
    if not MONGO_URI:
        return False
    try:
        get_client().admin.command("ping")
        return True
    except Exception:
        return False


def serialize_doc(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if not doc:
        return None

    out: dict[str, Any] = {}
    for key, value in doc.items():
        if key in {"embeddings", "__v"}:
            continue
        if hasattr(value, "isoformat"):
            out[key] = value.isoformat()
        elif isinstance(value, dict):
            out[key] = serialize_doc(value)
        elif isinstance(value, list):
            out[key] = [
                serialize_doc(v) if isinstance(v, dict) else v
                for v in value
            ]
        else:
            out[key] = str(value) if key == "_id" else value
    if "_id" in doc:
        out["id"] = str(doc["_id"])
        out["_id"] = str(doc["_id"])
    return out
