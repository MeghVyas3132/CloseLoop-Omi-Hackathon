import os
from dataclasses import dataclass


@dataclass
class Config:
    app_env: str = os.getenv("APP_ENV", "dev")
    port: int = int(os.getenv("PORT", "5000"))
    debug: bool = os.getenv("DEBUG", "true").lower() == "true"

    groq_api_key: str = os.getenv("GROQ_API_KEY", "")
    groq_model: str = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")

    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")

    webhook_secret: str = os.getenv("OMI_WEBHOOK_SECRET", "")

    crm_mode: str = os.getenv("CRM_MODE", "airtable").lower()
    allow_mock_fallback: bool = os.getenv("ALLOW_MOCK_FALLBACK", "false").lower() == "true"

    airtable_api_key: str = os.getenv("AIRTABLE_API_KEY", "")
    airtable_base_id: str = os.getenv("AIRTABLE_BASE_ID", "")
    airtable_contacts_table: str = os.getenv("AIRTABLE_CONTACTS_TABLE", "Contacts")
    airtable_name_field: str = os.getenv("AIRTABLE_NAME_FIELD", "Name")
    airtable_company_field: str = os.getenv("AIRTABLE_COMPANY_FIELD", "Company")

    db_path: str = os.getenv("DB_PATH", "omi_sync.db")
    ai_timeout_seconds: int = int(os.getenv("AI_TIMEOUT_SECONDS", "20"))
    ai_retries: int = int(os.getenv("AI_RETRIES", "2"))


config = Config()
