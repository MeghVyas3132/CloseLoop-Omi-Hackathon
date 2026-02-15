import hashlib
import json
import re
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Dict, List

from flask import Flask, jsonify, render_template, request
from pypdf import PdfReader

from ai_extractor import SalesIntelligenceExtractor
from config import config
from omi_handler import normalize_payload, parse_webhook_payload, payload_to_json, validate_signature
from salesforce_sync import SalesforceSync

app = Flask(__name__, static_folder="static", template_folder="templates")
executor = ThreadPoolExecutor(max_workers=4)

extractor = SalesIntelligenceExtractor(
    groq_api_key=config.groq_api_key,
    groq_model=config.groq_model,
    gemini_api_key=config.gemini_api_key,
    gemini_model=config.gemini_model,
    retries=config.ai_retries,
)
crm = SalesforceSync(
    mode=config.crm_mode,
    db_path=config.db_path,
    api_key=config.airtable_api_key,
    base_id=config.airtable_base_id,
    table_contacts=config.airtable_contacts_table,
    name_field=config.airtable_name_field,
    company_field=config.airtable_company_field,
    allow_mock_fallback=config.allow_mock_fallback,
)


def db_conn():
    return sqlite3.connect(config.db_path)


def init_db():
    conn = db_conn()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS transcript_logs (
            session_id TEXT PRIMARY KEY,
            created_at TEXT,
            transcript TEXT,
            payload_json TEXT,
            status TEXT,
            extraction_json TEXT,
            salesforce_json TEXT,
            error_message TEXT,
            updated_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS extraction_cache (
            cache_key TEXT PRIMARY KEY,
            extraction_json TEXT,
            created_at TEXT
        )
        """
    )
    conn.commit()
    conn.close()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def cache_key_for_transcript(transcript: str) -> str:
    return hashlib.sha256(transcript.encode("utf-8")).hexdigest()


def upsert_transcript_log(session_id: str, created_at: str, transcript: str, payload_json: str):
    conn = db_conn()
    conn.execute(
        """
        INSERT INTO transcript_logs (session_id, created_at, transcript, payload_json, status, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(session_id) DO UPDATE SET
          created_at=excluded.created_at,
          transcript=excluded.transcript,
          payload_json=excluded.payload_json,
          status=excluded.status,
          updated_at=excluded.updated_at
        """,
        (session_id, created_at, transcript, payload_json, "received", now_iso()),
    )
    conn.commit()
    conn.close()


def save_processing_result(session_id: str, extraction: Dict[str, Any], crm_result: Dict[str, Any], status: str = "processed"):
    conn = db_conn()
    conn.execute(
        "UPDATE transcript_logs SET extraction_json=?, salesforce_json=?, status=?, updated_at=? WHERE session_id=?",
        (json.dumps(extraction), json.dumps(crm_result), status, now_iso(), session_id),
    )
    conn.commit()
    conn.close()


def save_processing_error(session_id: str, error_message: str):
    conn = db_conn()
    conn.execute(
        "UPDATE transcript_logs SET status=?, error_message=?, updated_at=? WHERE session_id=?",
        ("error", error_message[:800], now_iso(), session_id),
    )
    conn.commit()
    conn.close()


def get_cached_extraction(key: str):
    conn = db_conn()
    row = conn.execute(
        "SELECT extraction_json FROM extraction_cache WHERE cache_key = ?",
        (key,),
    ).fetchone()
    conn.close()
    if not row:
        return None
    return json.loads(row[0])


def set_cached_extraction(key: str, extraction: Dict[str, Any]):
    conn = db_conn()
    conn.execute(
        "INSERT OR REPLACE INTO extraction_cache (cache_key, extraction_json, created_at) VALUES (?, ?, ?)",
        (key, json.dumps(extraction), now_iso()),
    )
    conn.commit()
    conn.close()


def _infer_company(text: str) -> str:
    patterns = [
        r"at\s+([A-Z][A-Za-z0-9&\- ]{2,})",
        r"from\s+([A-Z][A-Za-z0-9&\- ]{2,})",
    ]
    for p in patterns:
        m = re.search(p, text)
        if m:
            company = m.group(1).strip().strip(".,")
            company = re.split(r"\s+(?:and|but|because|so|that|which|who)\s+", company, maxsplit=1)[0]
            company = company.strip().strip(".,")
            return company
    return ""


def parse_messages(transcript: str) -> List[Dict[str, str]]:
    lines = [ln.strip() for ln in re.split(r"\n+", transcript) if ln.strip()]
    if len(lines) == 1:
        # Try sentence-level splitting for single paragraph transcripts with speaker tags.
        lines = [x.strip() for x in re.split(r"(?<=\.)\s+", transcript) if x.strip()]

    messages: List[Dict[str, str]] = []
    for ln in lines:
        if ":" in ln:
            speaker, text = ln.split(":", 1)
            speaker = speaker.strip()
            text = text.strip()
        else:
            speaker, text = "Customer", ln

        role = "rep" if speaker.lower() in {"rep", "sales", "sales rep", "agent", "user"} else "customer"
        messages.append({"role": role, "speaker": speaker, "text": text, "company": _infer_company(text)})

    if not messages:
        messages.append({"role": "customer", "speaker": "Customer", "text": transcript, "company": _infer_company(transcript)})
    return messages


def participants_from_messages(messages: List[Dict[str, str]]) -> List[Dict[str, str]]:
    participants: List[Dict[str, str]] = []
    seen = set()
    for m in messages:
        name = (m.get("speaker") or "").strip()
        if not name:
            continue
        key = (name.lower(), (m.get("company") or "").lower(), m.get("role"))
        if key in seen:
            continue
        seen.add(key)
        participants.append({"name": name, "company": m.get("company") or "", "role": m.get("role", "customer")})
    return participants


def process_transcript(payload: Dict[str, Any], fast_mode: bool = False) -> Dict[str, Any]:
    session_id = payload["session_id"]
    transcript = payload["transcript"]
    created_at = payload["created_at"]
    key = cache_key_for_transcript(transcript)

    try:
        extraction = get_cached_extraction(key)
        cache_hit = extraction is not None
        if not extraction or not fast_mode:
            extraction = extractor.extract(transcript, created_at)
            set_cached_extraction(key, extraction)

        messages = parse_messages(transcript)
        participants = participants_from_messages(messages)

        crm_result = crm.upsert_from_extraction(extraction, participants=participants)
        save_processing_result(session_id, extraction, crm_result)

        ai_message = crm_result.get("message") or "Done. I processed this conversation and updated Airtable."
        return {
            "session_id": session_id,
            "status": "processed",
            "cache_hit": cache_hit,
            "messages": messages,
            "ai_message": ai_message,
            "crm": crm_result,
            "salesforce": crm_result,
        }
    except Exception as exc:
        save_processing_error(session_id, str(exc))
        return {
            "session_id": session_id,
            "status": "error",
            "error": str(exc),
            "ai_message": f"I couldn't register this to Airtable: {exc}",
        }


@app.route("/")
def dashboard():
    return render_template("dashboard.html")


@app.post("/webhook")
def webhook():
    raw = request.get_data()
    signature = request.headers.get("X-Omi-Signature", "")
    if not validate_signature(raw, signature, config.webhook_secret):
        return jsonify({"ok": False, "error": "Invalid signature"}), 401

    payload = request.get_json(silent=True) or {}
    valid, message = parse_webhook_payload(payload)
    if not valid:
        return jsonify({"ok": False, "error": message}), 400

    payload = normalize_payload(payload)
    upsert_transcript_log(payload["session_id"], payload["created_at"], payload["transcript"], payload_to_json(payload))

    executor.submit(process_transcript, payload, False)
    return jsonify({"ok": True, "session_id": payload["session_id"], "status": "queued"}), 200


@app.post("/api/process-chat")
def process_chat():
    payload = request.get_json(silent=True) or {}
    transcript = (payload.get("transcript") or "").strip()
    if not transcript:
        return jsonify({"ok": False, "error": "transcript is required"}), 400

    data = {
        "session_id": payload.get("session_id") or f"chat-{uuid.uuid4().hex[:10]}",
        "transcript": transcript,
        "created_at": payload.get("created_at") or now_iso(),
        "segments": [],
    }

    upsert_transcript_log(data["session_id"], data["created_at"], data["transcript"], payload_to_json(data))
    result = process_transcript(data, fast_mode=bool(payload.get("fast_mode", False)))
    code = 200 if result.get("status") == "processed" else 500
    return jsonify({"ok": code == 200, **result}), code


@app.post("/api/process")
def process_compat():
    return process_chat()


@app.post("/api/upload-pdf")
def upload_pdf():
    if "file" not in request.files:
        return jsonify({"ok": False, "error": "file is required"}), 400

    file = request.files["file"]
    if not file.filename.lower().endswith(".pdf"):
        return jsonify({"ok": False, "error": "only PDF files are supported"}), 400

    try:
        reader = PdfReader(file.stream)
        text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
    except Exception as exc:
        return jsonify({"ok": False, "error": f"failed to parse PDF: {exc}"}), 400

    if not text:
        return jsonify({"ok": False, "error": "no readable text found in PDF"}), 400

    data = {
        "session_id": f"pdf-{uuid.uuid4().hex[:10]}",
        "transcript": text,
        "created_at": now_iso(),
        "segments": [],
    }
    upsert_transcript_log(data["session_id"], data["created_at"], data["transcript"], payload_to_json(data))
    result = process_transcript(data, fast_mode=False)
    code = 200 if result.get("status") == "processed" else 500
    return jsonify({"ok": code == 200, "transcript": text[:5000], **result}), code


@app.get("/api/activity")
def activity():
    conn = db_conn()
    rows = conn.execute(
        "SELECT session_id, status, updated_at, error_message FROM transcript_logs ORDER BY updated_at DESC LIMIT 20"
    ).fetchall()
    conn.close()

    return jsonify(
        {
            "activity": [
                {
                    "session_id": r[0],
                    "status": r[1],
                    "updated_at": r[2],
                    "error": r[3],
                }
                for r in rows
            ]
        }
    )


@app.get("/api/crm/snapshot")
def crm_snapshot():
    return jsonify(crm.snapshot())


@app.get("/api/mock-salesforce/snapshot")
def compat_snapshot():
    return jsonify(crm.snapshot())


@app.get("/health")
def health():
    return jsonify({"ok": True, "service": "omi-salesforce-sync", "time": now_iso()})


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=config.port, debug=config.debug)
