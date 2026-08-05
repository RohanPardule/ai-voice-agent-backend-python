import json
import os
from datetime import datetime, timezone
from typing import Any

_firestore: Any = None
_enabled = False

MEMORY_MESSAGE_LIMIT = int(os.getenv("FIREBASE_MEMORY_MESSAGE_LIMIT", "20"))

LEAD_FIELDS = (
    "name",
    "company",
    "email",
    "phone",
    "industry",
    "service",
    "project_type",
    "budget",
    "timeline",
    "challenges",
    "language",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_firebase() -> bool:
    global _firestore, _enabled

    creds_json = os.getenv("FIREBASE_CREDENTIALS_JSON", "").strip()
    creds_path = os.getenv("FIREBASE_CREDENTIALS_PATH", "").strip()

    if not creds_json and not creds_path:
        return False

    try:
        import firebase_admin
        from firebase_admin import credentials, firestore

        if not firebase_admin._apps:
            if creds_json:
                cred = credentials.Certificate(json.loads(creds_json))
            else:
                cred = credentials.Certificate(creds_path)
            firebase_admin.initialize_app(cred)

        _firestore = firestore.client()
        _enabled = True
        return True
    except Exception:
        _firestore = None
        _enabled = False
        return False


def is_enabled() -> bool:
    return _enabled and _firestore is not None


def _users():
    return _firestore.collection("users")


def _user_ref(user_id: str):
    return _users().document(user_id)


def _messages_ref(user_id: str):
    return _user_ref(user_id).collection("messages")


def _calls_ref(user_id: str):
    return _user_ref(user_id).collection("calls")


def start_call(user_id: str, call_id: str) -> None:
    if not is_enabled():
        return

    _calls_ref(user_id).document(call_id).set(
        {
            "call_id": call_id,
            "user_id": user_id,
            "status": "active",
            "started_at": _now(),
        },
        merge=True,
    )
    _user_ref(user_id).set({"updated_at": _now()}, merge=True)


def end_call(user_id: str, call_id: str, reason: str | None = None) -> None:
    if not is_enabled():
        return

    _calls_ref(user_id).document(call_id).set(
        {
            "status": "ended",
            "ended_at": _now(),
            "hangup_reason": reason,
        },
        merge=True,
    )


def save_message(user_id: str, call_id: str, role: str, text: str) -> str | None:
    if not is_enabled() or not text.strip():
        return None

    doc_ref = _messages_ref(user_id).document()
    doc_ref.set(
        {
            "call_id": call_id,
            "role": role,
            "text": text.strip(),
            "created_at": _now(),
        }
    )
    _user_ref(user_id).set({"updated_at": _now(), "last_call_id": call_id}, merge=True)
    return doc_ref.id


def update_profile(user_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    if not is_enabled():
        return {}

    cleaned = {k: v for k, v in fields.items() if k in LEAD_FIELDS and v is not None and str(v).strip()}
    if not cleaned:
        return {}

    cleaned["updated_at"] = _now()
    _user_ref(user_id).set(cleaned, merge=True)
    return cleaned


def get_profile(user_id: str) -> dict[str, Any]:
    if not is_enabled():
        return {}

    doc = _user_ref(user_id).get()
    if not doc.exists:
        return {}

    data = doc.to_dict() or {}
    return {k: data[k] for k in LEAD_FIELDS if data.get(k)}


def get_recent_messages(user_id: str, limit: int = MEMORY_MESSAGE_LIMIT) -> list[dict[str, Any]]:
    if not is_enabled():
        return []

    query = (
        _messages_ref(user_id)
        .order_by("created_at", direction="DESCENDING")
        .limit(limit)
    )
    rows = []
    for doc in query.stream():
        data = doc.to_dict() or {}
        rows.append(
            {
                "role": data.get("role"),
                "text": data.get("text"),
                "call_id": data.get("call_id"),
                "created_at": data.get("created_at"),
            }
        )
    rows.reverse()
    return rows


def build_memory_context(user_id: str) -> str:
    profile = get_profile(user_id)
    messages = get_recent_messages(user_id)

    if not profile and not messages:
        return ""

    parts = ["# RETURNING CALLER MEMORY", "Use naturally. Do not read the full history aloud. Confirm if details change."]

    if profile:
        details = ", ".join(f"{k.replace('_', ' ').title()}: {v}" for k, v in profile.items())
        parts.append(f"Known details: {details}")

    if messages:
        parts.append("Recent conversation:")
        for msg in messages:
            role = "User" if msg.get("role") == "user" else "Agent"
            parts.append(f"- {role}: {msg.get('text', '')}")

    return "\n".join(parts)


def get_user_memory(user_id: str) -> dict[str, Any]:
    return {
        "user_id": user_id,
        "profile": get_profile(user_id),
        "messages": get_recent_messages(user_id),
        "memory_context": build_memory_context(user_id),
    }


# Initialize on import; safe to skip if credentials are missing.
init_firebase()
