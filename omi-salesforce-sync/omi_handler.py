import hashlib
import hmac
import json
import re
from datetime import datetime
from typing import Any, Dict, Tuple


TRANSCRIPT_CHAR_LIMIT = 20000


def sanitize_text(text: str) -> str:
    if not text:
        return ""
    clean = re.sub(r"[^\x09\x0A\x0D\x20-\x7E]", " ", text)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean[:TRANSCRIPT_CHAR_LIMIT]


def validate_signature(raw_body: bytes, provided_signature: str, secret: str) -> bool:
    if not secret:
        return True
    if not provided_signature:
        return False

    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    candidate = provided_signature.replace("sha256=", "").strip()
    return hmac.compare_digest(expected, candidate)


def parse_webhook_payload(payload: Dict[str, Any]) -> Tuple[bool, str]:
    required = ["session_id", "transcript", "created_at"]
    missing = [key for key in required if key not in payload]
    if missing:
        return False, f"Missing required fields: {', '.join(missing)}"

    if not isinstance(payload.get("session_id"), str) or not payload.get("session_id").strip():
        return False, "session_id must be a non-empty string"

    if not isinstance(payload.get("transcript"), str) or not payload.get("transcript").strip():
        return False, "transcript must be a non-empty string"

    try:
        datetime.fromisoformat(payload["created_at"].replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return False, "created_at must be ISO8601"

    segments = payload.get("segments", [])
    if segments and not isinstance(segments, list):
        return False, "segments must be a list"

    return True, "ok"


def normalize_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    normalized = dict(payload)
    # Incomplete transcripts are sanitized and truncated; missing optional segment fields
    # are normalized to safe defaults so downstream extraction can still run.
    normalized["transcript"] = sanitize_text(payload.get("transcript", ""))

    safe_segments = []
    for segment in payload.get("segments", []):
        if not isinstance(segment, dict):
            continue
        safe_segments.append(
            {
                "speaker": sanitize_text(str(segment.get("speaker", ""))),
                "text": sanitize_text(str(segment.get("text", ""))),
                "timestamp": str(segment.get("timestamp", "")),
            }
        )
    normalized["segments"] = safe_segments
    return normalized


def payload_to_json(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=True)
