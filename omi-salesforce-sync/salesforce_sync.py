import re
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

from pyairtable import Api


class MockCRM:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._ensure_tables()

    def _conn(self):
        return sqlite3.connect(self.db_path)

    def _ensure_tables(self):
        conn = self._conn()
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS crm_contacts (
                id TEXT PRIMARY KEY,
                name TEXT,
                company TEXT,
                created_at TEXT
            )
            """
        )
        conn.commit()
        conn.close()

    def upsert_contacts(self, contacts: List[Dict[str, str]]) -> Dict[str, Any]:
        conn = self._conn()
        now = datetime.now(timezone.utc).isoformat()
        ids: List[str] = []
        try:
            for c in contacts:
                name = (c.get("name") or "").strip()
                company = (c.get("company") or "").strip()
                if not name and not company:
                    continue
                rec_id = f"ct_{uuid.uuid4().hex[:12]}"
                conn.execute(
                    "INSERT INTO crm_contacts (id, name, company, created_at) VALUES (?,?,?,?)",
                    (rec_id, name or "Unknown", company or "Unknown", now),
                )
                ids.append(rec_id)
            conn.commit()
        finally:
            conn.close()

        return {
            "mode": "mock",
            "backend": "mock",
            "status": "success",
            "contact_ids": ids,
            "count": len(ids),
            "message": f"Saved {len(ids)} contact(s) in local mock CRM.",
        }

    def snapshot(self) -> Dict[str, Any]:
        conn = self._conn()
        rows = conn.execute("SELECT id,name,company,created_at FROM crm_contacts ORDER BY created_at DESC LIMIT 50").fetchall()
        conn.close()
        return {
            "contacts": [
                {"id": r[0], "name": r[1], "company": r[2], "created_at": r[3]} for r in rows
            ]
        }


class AirtableSync:
    def __init__(
        self,
        mode: str,
        db_path: str,
        api_key: str = "",
        base_id: str = "",
        table_contacts: str = "Contacts",
        name_field: str = "Name",
        company_field: str = "Company",
        allow_mock_fallback: bool = False,
        **_: Any,
    ):
        self.mode = mode
        self.mock = MockCRM(db_path)
        self.allow_mock_fallback = allow_mock_fallback

        self.api = Api(api_key) if api_key else None
        self.base_id = base_id
        self.table_contacts = table_contacts
        self.name_field = name_field
        self.company_field = company_field

    def upsert_from_extraction(self, extracted: Dict[str, Any], participants: List[Dict[str, str]] = None) -> Dict[str, Any]:
        contacts = self._build_contacts(extracted, participants or [])
        if self.mode != "airtable":
            return self.mock.upsert_contacts(contacts)

        if not self.api or not self.base_id:
            if self.allow_mock_fallback:
                out = self.mock.upsert_contacts(contacts)
                out["warning"] = "Airtable credentials missing; used mock fallback."
                return out
            raise ValueError("Airtable mode requires AIRTABLE_API_KEY and AIRTABLE_BASE_ID")

        try:
            table = self.api.table(self.base_id, self.table_contacts)
            ids = []
            for contact in contacts:
                record = self._create_contact(table, contact.get("name"), contact.get("company"))
                ids.append(record["id"])
            return {
                "mode": "airtable",
                "backend": "airtable",
                "status": "success",
                "contact_ids": ids,
                "count": len(ids),
                "message": f"Registered {len(ids)} contact(s) in your Airtable base.",
            }
        except Exception as exc:
            if self.allow_mock_fallback:
                out = self.mock.upsert_contacts(contacts)
                out["warning"] = f"Airtable unavailable; used mock fallback: {exc}"
                return out
            raise

    def _build_contacts(self, extracted: Dict[str, Any], participants: List[Dict[str, str]]) -> List[Dict[str, str]]:
        contacts: List[Dict[str, str]] = []

        c = extracted.get("contact", {})
        contacts.append({"name": c.get("name") or "", "company": c.get("company") or ""})

        for p in participants:
            if p.get("role") == "rep":
                continue
            contacts.append({"name": p.get("name") or "", "company": p.get("company") or ""})

        unique: List[Tuple[str, str]] = []
        deduped: List[Dict[str, str]] = []
        for c in contacts:
            key = ((c.get("name") or "").strip().lower(), (c.get("company") or "").strip().lower())
            if key in unique:
                continue
            if not key[0] and not key[1]:
                continue
            unique.append(key)
            deduped.append({"name": c.get("name") or "", "company": c.get("company") or ""})
        return deduped

    def _create_contact(self, table, name: str, company: str):
        # Try preferred fields first, then common aliases in case Airtable schema differs.
        candidate_payloads = [
            {self.name_field: name, self.company_field: company},
            {"Name": name, "Company": company},
            {"Full Name": name, "Company": company},
            {"Person Name": name, "Corp Name": company},
            {"name": name, "company": company},
            {"Name": name},
            {"Full Name": name},
        ]

        last_error = None
        for payload in candidate_payloads:
            payload = {k: v for k, v in payload.items() if v}
            if not payload:
                continue
            try:
                return self._safe_create(table, payload)
            except Exception as exc:
                last_error = exc
                continue

        if last_error:
            raise last_error
        raise ValueError("No valid contact payload could be created")

    def _safe_create(self, table, fields: Dict[str, Any]):
        payload = dict(fields)
        for _ in range(8):
            try:
                return table.create(payload)
            except Exception as exc:
                bad_field = self._extract_bad_field(str(exc))
                if bad_field and bad_field in payload:
                    payload.pop(bad_field, None)
                    if not payload:
                        raise
                    continue
                raise
        return table.create(payload)

    def _extract_bad_field(self, message: str):
        patterns = [
            r'Unknown field name:\s*"([^"]+)"',
            r'Field\s*"([^"]+)"\s*cannot accept',
            r'Cannot parse field\s*"([^"]+)"',
        ]
        for pattern in patterns:
            m = re.search(pattern, message)
            if m:
                return m.group(1)
        return None

    def snapshot(self) -> Dict[str, Any]:
        return self.mock.snapshot()


SalesforceSync = AirtableSync
