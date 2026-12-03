from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _clean_env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip().strip('"').strip("'").strip()


def _parse_csv_env(name: str, default: str) -> tuple[str, ...]:
    raw = _clean_env(name, default)
    return tuple(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    port: int = int(_clean_env("PORT", "3000") or "3000")
    admin_password: str = _clean_env("ADMIN_PASSWORD", "")
    demo_mode: bool = _clean_env("DEMO_MODE", "false").lower() == "true"
    llm_provider: str = _clean_env("LLM_PROVIDER", "gemini").lower()
    llm_model: str = _clean_env("GEMINI_MODEL") or _clean_env("LLM_MODEL") or "gemini-3.5-flash-lite"
    gemini_fallback_models: tuple[str, ...] = _parse_csv_env(
        "GEMINI_FALLBACK_MODELS",
        "gemini-3.1-flash-lite,gemini-3.6-flash,gemini-3.8-flash,gemma-4-31b-it",
    )
    llm_api_key: str = (
        _clean_env("GEMINI_API_KEY")
        or _clean_env("GOOGLE_API_KEY")
        or _clean_env("LLM_API_KEY")
    )
    groq_api_key: str = _clean_env("GROQ_API_KEY")
    database_url: str = _clean_env("DATABASE_URL", "")
    db_path: str = _clean_env("DB_PATH", str(BASE_DIR / "data" / "messages.db"))
    knowledge_base_path: str = _clean_env("KNOWLEDGE_BASE_PATH", str(BASE_DIR / "data" / "knowledge_base.json"))
    whatsapp_verify_token: str = _clean_env("WHATSAPP_VERIFY_TOKEN", "")
    max_message_length: int = 5000
    gmail_user: str = _clean_env("GMAIL_USER", "artificialintelligenceppt@gmail.com")
    gmail_app_password: str = _clean_env("GMAIL_APP_PASSWORD", "").replace(" ", "")
    gmail_client_id: str = _clean_env("GMAIL_CLIENT_ID", "")
    gmail_client_secret: str = _clean_env("GMAIL_CLIENT_SECRET", "")
    gmail_refresh_token: str = _clean_env("GMAIL_REFRESH_TOKEN", "")
    gmail_poll_seconds: int = max(3, int(_clean_env("GMAIL_POLL_SECONDS", "10") or "10"))
    gmail_auto_sync: bool = _clean_env("GMAIL_AUTO_SYNC", "true").lower() == "true"
    resend_api_key: str = _clean_env("RESEND_API_KEY", "")
    resend_from_email: str = _clean_env("RESEND_FROM_EMAIL", "")

    @property
    def gmail_oauth_configured(self) -> bool:
        return bool(self.gmail_client_id and self.gmail_client_secret and self.gmail_refresh_token)

    @property
    def resend_configured(self) -> bool:
        key = self.resend_api_key
        return bool(key and not key.startswith("<") and "PASTE_" not in key.upper())

    @property
    def gmail_configured(self) -> bool:
        pwd = self.gmail_app_password
        return bool(
            self.gmail_user
            and pwd
            and not pwd.startswith("<")
            and "PASTE_" not in pwd.upper()
        )


settings = Settings()