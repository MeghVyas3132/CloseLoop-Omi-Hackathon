import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from groq import Groq

try:
    import google.generativeai as genai
except Exception:  # pragma: no cover
    genai = None


def _default_result() -> Dict[str, Any]:
    return {
        "contact": {
            "name": None,
            "email": None,
            "phone": None,
            "title": None,
            "company": None,
        },
        "opportunity": {
            "deal_amount": None,
            "close_date": None,
            "stage": "Discovery",
            "probability": 40,
        },
        "pain_points": [],
        "requirements": [],
        "competitors": [],
        "next_actions": [],
        "objections": [],
        "decision_makers": [],
        "urgency_level": "Medium",
        "call_summary": "",
        "key_quotes": [],
        "confidence": 0.55,
    }


def _extract_first(pattern: str, text: str) -> Optional[str]:
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return None
    return match.group(1).strip()


def _heuristic_fallback(transcript: str) -> Dict[str, Any]:
    # Last-resort fallback so the hackathon demo keeps moving even when LLM APIs fail.
    result = _default_result()

    email = _extract_first(r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})", transcript)
    phone = _extract_first(r"(\+?\d[\d\-\s()]{8,}\d)", transcript)

    amount_match = re.search(r"(?:\$|usd\s*)(\d{1,3}(?:,\d{3})*|\d+)(?:\s*(k|thousand|m|million))?", transcript, re.IGNORECASE)
    amount = None
    if amount_match:
        base = int(amount_match.group(1).replace(",", ""))
        suffix = (amount_match.group(2) or "").lower()
        if suffix in {"k", "thousand"}:
            base *= 1000
        elif suffix in {"m", "million"}:
            base *= 1_000_000
        amount = base

    result["contact"]["email"] = email
    result["contact"]["phone"] = phone
    result["opportunity"]["deal_amount"] = amount

    urgency_signals = ["asap", "urgent", "this week", "within two weeks", "immediately"]
    if any(signal in transcript.lower() for signal in urgency_signals):
        result["urgency_level"] = "High"
        result["opportunity"]["probability"] = 70

    if "proposal" in transcript.lower():
        result["opportunity"]["stage"] = "Proposal"
    elif "negot" in transcript.lower():
        result["opportunity"]["stage"] = "Negotiation"

    result["call_summary"] = "Heuristic extraction used because all LLM providers failed or were unavailable."
    result["confidence"] = 0.4
    return result


def _resolve_relative_dates(text: str, base_dt: datetime) -> Optional[str]:
    lower = text.lower()
    if "within 2 weeks" in lower or "within two weeks" in lower:
        return (base_dt + timedelta(days=14)).date().isoformat()
    if "next month" in lower:
        nxt = (base_dt.replace(day=1) + timedelta(days=35)).replace(day=15)
        return nxt.date().isoformat()
    if "q2" in lower:
        return f"{base_dt.year}-06-30"
    if "q3" in lower:
        return f"{base_dt.year}-09-30"
    return None


class SalesIntelligenceExtractor:
    def __init__(
        self,
        groq_api_key: str,
        groq_model: str,
        gemini_api_key: str,
        gemini_model: str,
        retries: int = 2,
    ):
        self.groq_client = Groq(api_key=groq_api_key) if groq_api_key else None
        self.groq_model = groq_model
        self.gemini_api_key = gemini_api_key
        self.gemini_model = gemini_model
        self.retries = retries

    def _prompt(self, transcript: str, created_at: str) -> str:
        return f"""
You are a sales intelligence AI. Analyze this sales conversation transcript and extract structured information.
Only extract information explicitly mentioned. Use null for missing fields. Infer opportunity stage.
For relative dates, resolve based on conversation date {created_at}.
Return JSON only.
Schema:
{{
  "contact": {{"name": null, "email": null, "phone": null, "title": null, "company": null}},
  "opportunity": {{"deal_amount": null, "close_date": null, "stage": "Prospecting|Discovery|Proposal|Negotiation|Closed Won|Closed Lost", "probability": 0}},
  "pain_points": [],
  "requirements": [],
  "competitors": [],
  "next_actions": [{{"task": "", "due_date": null, "priority": "High|Medium|Low"}}],
  "objections": [],
  "decision_makers": [],
  "urgency_level": "High|Medium|Low",
  "call_summary": "",
  "key_quotes": []
}}
Transcript:
{transcript}
""".strip()

    def extract(self, transcript: str, created_at: str) -> Dict[str, Any]:
        prompt = self._prompt(transcript, created_at)

        groq_result = self._extract_with_groq(prompt)
        if groq_result:
            groq_result.setdefault("confidence", 0.84)
            return self._enrich_dates(groq_result, transcript, created_at)

        gemini_result = self._extract_with_gemini(prompt)
        if gemini_result:
            gemini_result.setdefault("confidence", 0.8)
            return self._enrich_dates(gemini_result, transcript, created_at)

        return _heuristic_fallback(transcript)

    def _extract_with_groq(self, prompt: str) -> Optional[Dict[str, Any]]:
        if not self.groq_client:
            return None

        for attempt in range(self.retries + 1):
            try:
                response = self.groq_client.chat.completions.create(
                    model=self.groq_model,
                    temperature=0,
                    response_format={"type": "json_object"},
                    messages=[{"role": "user", "content": prompt}],
                )
                content = response.choices[0].message.content or ""
                parsed = self._parse_json(content)
                if parsed:
                    return parsed
            except Exception:
                # Groq failure handling: retry with backoff, then hand over to Gemini.
                if attempt == self.retries:
                    return None
                time.sleep(1.1 * (attempt + 1))
        return None

    def _extract_with_gemini(self, prompt: str) -> Optional[Dict[str, Any]]:
        if not self.gemini_api_key or not genai:
            return None

        genai.configure(api_key=self.gemini_api_key)
        model = genai.GenerativeModel(self.gemini_model)

        for attempt in range(self.retries + 1):
            try:
                response = model.generate_content(
                    prompt,
                    generation_config={"temperature": 0},
                )
                content = (response.text or "").strip()
                parsed = self._parse_json(content)
                if parsed:
                    return parsed
            except Exception:
                if attempt == self.retries:
                    return None
                time.sleep(1.1 * (attempt + 1))
        return None

    def _parse_json(self, text: str) -> Optional[Dict[str, Any]]:
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?", "", cleaned).strip()
            cleaned = re.sub(r"```$", "", cleaned).strip()
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            start = cleaned.find("{")
            end = cleaned.rfind("}")
            if start >= 0 and end > start:
                try:
                    return json.loads(cleaned[start : end + 1])
                except json.JSONDecodeError:
                    return None
            return None

    def _enrich_dates(self, parsed: Dict[str, Any], transcript: str, created_at: str) -> Dict[str, Any]:
        base_dt = datetime.now(timezone.utc)
        try:
            base_dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        except ValueError:
            pass

        opp = parsed.get("opportunity", {})
        if not opp.get("close_date"):
            inferred = _resolve_relative_dates(transcript, base_dt)
            if inferred:
                opp["close_date"] = inferred
        parsed["opportunity"] = opp

        actions = parsed.get("next_actions", [])
        for action in actions:
            if not isinstance(action, dict):
                continue
            if not action.get("due_date"):
                inferred = _resolve_relative_dates(action.get("task", ""), base_dt)
                if inferred:
                    action["due_date"] = inferred

        return parsed
