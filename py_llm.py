from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import httpx

from py_config import settings
from py_db import MessageDatabase
from py_validator import CATEGORIES, PRIORITIES, SENTIMENTS, validate_analysis

logger = logging.getLogger("message_intelligence")

SYSTEM_PROMPT = "\n".join(
    [
        "You are a business message analyst for an internal operations inbox.",
        "Classify and extract structured information from the incoming customer message.",
        "",
        "Rules:",
        '1. NEVER invent or guess names, dates, amounts, products, or order numbers. Only include details explicitly stated in the message.',
        '2. Use human-readable labels in details such as "Date", "Name", "Order number", "Invoice number", "Amount", "Product", "Company".',
        '3. Populate extractedEntities with: names (people/companies explicitly mentioned), dates (each with raw_text and resolved_date in YYYY-MM-DD if calculable from receivedAt, else null), and requestedActions.',
        "4. Set reviewRequired = true for: unclear or incomplete messages, complaints, legal threats, payment disputes, refund or cancellation requests, and urgent disruptions.",
        "5. Populate missingInformation when details are missing or ambiguous.",
        '6. For unclear messages (category "Unclear"), suggestedReply must politely ask for clarification and must NOT promise a specific follow-up action.',
        "7. Keep recommendedAction and suggestedReply in plain, professional business language with no technical or AI terminology.",
    ]
)

JSON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "category",
        "priority",
        "sentiment",
        "recommendedAction",
        "details",
        "extractedEntities",
        "missingInformation",
        "suggestedReply",
        "reviewRequired",
        "reviewReason",
    ],
    "properties": {
        "category": {"type": "string", "enum": CATEGORIES},
        "priority": {"type": "string", "enum": PRIORITIES},
        "sentiment": {"type": "string", "enum": SENTIMENTS},
        "recommendedAction": {"type": "string"},
        "details": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["label", "value"],
                "properties": {
                    "label": {"type": "string"},
                    "value": {"type": "string"},
                },
            },
        },
        "extractedEntities": {
            "type": "object",
            "additionalProperties": False,
            "required": ["names", "dates", "requestedActions"],
            "properties": {
                "names": {"type": "array", "items": {"type": "string"}},
                "dates": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["raw_text", "resolved_date"],
                        "properties": {
                            "raw_text": {"type": "string"},
                            "resolved_date": {"type": ["string", "null"]},
                        },
                    },
                },
                "requestedActions": {"type": "array", "items": {"type": "string"}},
            },
        },
        "missingInformation": {"type": "array", "items": {"type": "string"}},
        "suggestedReply": {"type": "string"},
        "reviewRequired": {"type": "boolean"},
        "reviewReason": {"type": "string"},
    },
}


def _call_openai(message_text: str, api_key: str, model: str, received_at: str) -> dict[str, Any]:
    if not api_key or api_key == "your_api_key_here":
        raise RuntimeError("LLM_API_KEY is not configured")

    resp = httpx.post(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        json={
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Received At: {received_at}\nMessage:\n{message_text}"},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "message_analysis",
                    "strict": True,
                    "schema": JSON_SCHEMA,
                },
            },
        },
        timeout=30.0,
    )
    if resp.status_code >= 400:
        detail = ""
        try:
            err_json = resp.json()
            detail = err_json.get("error", {}).get("message", "")
        except Exception:
            detail = resp.text[:200]
        raise RuntimeError(f"LLM API error ({resp.status_code}): {detail}".strip())
    data = resp.json()
    content = data["choices"][0]["message"]["content"]
    return json.loads(content)


def _call_gemini(message_text: str, api_key: str, model: str, received_at: str) -> dict[str, Any]:
    if not api_key or api_key == "your_api_key_here":
        raise RuntimeError("LLM_API_KEY is not configured")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    resp = httpx.post(
        url,
        headers={"Content-Type": "application/json"},
        json={
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": f"Received At: {received_at}\nMessage:\n{message_text}"}]}],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseSchema": {
                    "type": "OBJECT",
                    "required": JSON_SCHEMA["required"],
                    "properties": {
                        "category": {"type": "STRING", "enum": CATEGORIES},
                        "priority": {"type": "STRING", "enum": PRIORITIES},
                        "sentiment": {"type": "STRING", "enum": SENTIMENTS},
                        "recommendedAction": {"type": "STRING"},
                        "details": {
                            "type": "ARRAY",
                            "items": {
                                "type": "OBJECT",
                                "required": ["label", "value"],
                                "properties": {
                                    "label": {"type": "STRING"},
                                    "value": {"type": "STRING"},
                                },
                            },
                        },
                        "extractedEntities": {
                            "type": "OBJECT",
                            "required": ["names", "dates", "requestedActions"],
                            "properties": {
                                "names": {"type": "ARRAY", "items": {"type": "STRING"}},
                                "dates": {
                                    "type": "ARRAY",
                                    "items": {
                                        "type": "OBJECT",
                                        "required": ["raw_text", "resolved_date"],
                                        "properties": {
                                            "raw_text": {"type": "STRING"},
                                            "resolved_date": {"type": "STRING", "nullable": True},
                                        },
                                    },
                                },
                                "requestedActions": {"type": "ARRAY", "items": {"type": "STRING"}},
                            },
                        },
                        "missingInformation": {"type": "ARRAY", "items": {"type": "STRING"}},
                        "suggestedReply": {"type": "STRING"},
                        "reviewRequired": {"type": "BOOLEAN"},
                        "reviewReason": {"type": "STRING"},
                    },
                },
            },
        },
        timeout=30.0,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"LLM API error ({resp.status_code}): {resp.text[:200]}")
    data = resp.json()
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)


def analyze_with_llm(
    message_text: str,
    llm_client: Optional[Callable[[str], dict[str, Any]]] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    received_at: Optional[str] = None,
) -> dict[str, Any]:
    if not isinstance(message_text, str) or not message_text.strip():
        raise ValueError("Message text is required")

    ts = received_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    if llm_client is not None:
        parsed = llm_client(message_text)
    else:
        chosen_provider = (provider or settings.llm_provider or "openai").lower()
        chosen_key = api_key if api_key is not None else settings.llm_api_key
        if chosen_provider == "gemini":
            chosen_model = model or settings.llm_model or "gemini-2.0-flash"
            parsed = _call_gemini(message_text, chosen_key, chosen_model, ts)
        else:
            chosen_model = model or settings.llm_model or "gpt-4o-mini"
            parsed = _call_openai(message_text, chosen_key, chosen_model, ts)

    return validate_analysis(parsed, message_text)


def analyze_message_sync(
    msg_id: int,
    message_text: str,
    db: MessageDatabase,
    llm_client: Optional[Callable[[str], dict[str, Any]]] = None,
    received_at: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    try:
        analysis = analyze_with_llm(message_text, llm_client=llm_client, received_at=received_at)
        return db.update_analysis_success(msg_id, analysis)
    except Exception as exc:
        logger.error("Message %s analysis failed: %s", msg_id, exc)
        db.increment_retry(msg_id)
        return db.mark_analysis_failed(msg_id, str(exc))


def analyze_with_retry(
    msg_id: int,
    message_text: str,
    db: MessageDatabase,
    llm_client: Optional[Callable[[str], dict[str, Any]]] = None,
    max_retries: int = 3,
    retry_delay_seconds: float = 1.0,
) -> Optional[dict[str, Any]]:
    last_error = ""
    for attempt in range(1, max_retries + 1):
        try:
            analysis = analyze_with_llm(message_text, llm_client=llm_client)
            return db.update_analysis_success(msg_id, analysis)
        except Exception as exc:
            last_error = str(exc)
            logger.error("Message %s attempt %s/%s failed: %s", msg_id, attempt, max_retries, exc)
            db.increment_retry(msg_id)
            if attempt < max_retries and retry_delay_seconds > 0:
                time.sleep(retry_delay_seconds)
    return db.mark_analysis_failed(msg_id, last_error)
