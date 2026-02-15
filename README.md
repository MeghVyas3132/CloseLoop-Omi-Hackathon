# OmiSync for Airtable - Ambient Sales Intelligence

Hackathon-ready Flask app that ingests Omi conversation transcripts, extracts sales intelligence with Groq (Gemini fallback), and syncs to Airtable. Airtable is used as Salesforce-lite for speed, and the same object mapping can be redirected to Salesforce later.

## What this demo does
- Receives transcripts via `POST /webhook`
- Validates and sanitizes payloads
- Extracts structured sales insights with Groq LLM (Gemini + heuristic fallbacks)
- Syncs extracted data to CRM:
  - `airtable` mode: writes records to Airtable tables
  - `mock` mode: SQLite-backed simulated CRM for offline demos
- Shows dashboard for input, extraction, sync status, and recent activity

## Project structure
```text
omi-salesforce-sync/
├── app.py
├── omi_handler.py
├── ai_extractor.py
├── salesforce_sync.py      # contains Airtable + mock CRM sync logic
├── config.py
├── requirements.txt
├── .env.example
├── static/
│   ├── css/dashboard.css
│   └── js/dashboard.js
├── templates/
│   └── dashboard.html
├── tests/
│   └── sample_transcripts.json
└── README.md
```

## Setup
```bash
cd omi-salesforce-sync
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set at minimum:
- `GROQ_API_KEY`
- `CRM_MODE=airtable` (or `mock`)
- `AIRTABLE_API_KEY`
- `AIRTABLE_BASE_ID`

Optional table names:
- `AIRTABLE_CONTACTS_TABLE` (default `Contacts`)
- `AIRTABLE_OPPORTUNITIES_TABLE` (default `Opportunities`)
- `AIRTABLE_TASKS_TABLE` (default `Tasks`)
- `AIRTABLE_NOTES_TABLE` (default `Notes`)

Run:
```bash
export $(grep -v '^#' .env | xargs)
python3 app.py
```

Open:
- `http://localhost:5000` (or the configured port)

## API endpoints
- `GET /` Dashboard
- `POST /webhook` Omi webhook receiver
- `POST /api/process` Process one transcript immediately
- `GET /api/samples` Sample transcripts
- `POST /api/simulate_omi` Simulate Omi event
- `GET /api/activity` Last 10 processed calls
- `GET /api/session/<session_id>` Full session detail
- `GET /api/crm/snapshot` Snapshot of simulated CRM records

Compatibility alias:
- `GET /api/mock-salesforce/snapshot` (legacy path)

## Demo script (judge-friendly)
1. Show empty CRM state in dashboard.
2. Pick a sample call and click **Simulate Omi Webhook**.
3. Narrate flow: "Omi transcript -> AI extraction -> Airtable sync".
4. Show created contact/opportunity/task IDs.
5. Mention: "Airtable is our Salesforce-lite demo target; mapping is ready to swap to Salesforce objects."

## Troubleshooting
- If Airtable sync fails, app falls back to mock CRM with warning in sync output.
- If AI extraction is weak, verify `GROQ_API_KEY` and transcript quality.
- If webhook returns `401`, check `OMI_WEBHOOK_SECRET` signature settings.

## Notes
- Built for hackathon speed and reliable demo flow.
- Airtable backend keeps integration simple while preserving Salesforce-ready data mapping.
