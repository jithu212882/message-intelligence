from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    port: int = int(os.getenv("PORT", "3000"))
    admin_password: str = os.getenv("ADMIN_PASSWORD", "admin123")
    demo_mode: bool = os.getenv("DEMO_MODE", "false").strip().lower() == "true"
    llm_provider: str = os.getenv("LLM_PROVIDER", "openai").strip().lower()
    llm_model: str = os.getenv("LLM_MODEL", "gpt-4o-mini").strip()
    llm_api_key: str = (os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or "").strip()
    db_path: str = os.getenv("DB_PATH", str(BASE_DIR / "data" / "messages.db"))
    max_message_length: int = 5000


settings = Settings()
