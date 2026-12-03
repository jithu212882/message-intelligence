from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Literal, Optional

import httpx
from google import genai
from google.genai import types
from pydantic import BaseModel

from py_config import settings
from py_db import MessageDatabase
from py_knowledge import lookup_knowledge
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
        '5. Urgency rules: Phrases such as "as soon as possible", "ASAP", "urgent", "immediately", "by today", or "EOD" MUST be classified as High priority.',
        "6. Populate missingInformation when details are missing or ambiguous.",
        '7. For unclear messages (category "Unclear"), suggestedReply and suggestedReplies must stay grounded in the message wording and politely ask a targeted clarifying question without promising unverified dates or actions.',
        "8. ALWAYS populate suggestedReplies with 3 to 4 distinct, message-specific reply options referencing the sender's topic, product/quotation, or timeline (never generic boilerplate): Option 1 = warm acknowledgment referencing exact details; Option 2 = proactive next-step confirmation; Option 3 = targeted clarifying question; Option 4 = brief executive one-liner.",
        "9. Keep recommendedAction, suggestedReply, and suggestedReplies in plain, professional business language with no technical or AI terminology.",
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
        "suggestedReplies",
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
        "suggestedReplies": {"type": "array", "items": {"type": "string"}},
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


class _DetailItem(BaseModel):
    label: str
    value: str


class _DateItem(BaseModel):
    raw_text: str
    resolved_date: Optional[str] = None


class _ExtractedEntities(BaseModel):
    names: list[str]
    dates: list[_DateItem]
    requestedActions: list[str]


class _GeminiAnalysisSchema(BaseModel):
    category: Literal[
        "Quotation received",
        "Request for quotation",
        "Support request",
        "Complaint",
        "Meeting request",
        "Order update",
        "Payment follow-up",
        "Urgent escalation",
        "General inquiry",
        "Unclear",
    ]
    priority: Literal["Low", "Medium", "High"]
    sentiment: Literal["Positive", "Neutral", "Negative"]
    recommendedAction: str
    details: list[_DetailItem]
    extractedEntities: _ExtractedEntities
    missingInformation: list[str]
    suggestedReply: str
    suggestedReplies: list[str]
    reviewRequired: bool
    reviewReason: str


def _build_gemini_model_chain(primary_model: str) -> list[str]:
    chain: list[str] = []
    for candidate in (primary_model, *settings.gemini_fallback_models):
        name = (candidate or "").strip()
        if name and name not in chain:
            chain.append(name)
    return chain


def _is_retryable_model_error(exc: Exception) -> bool:
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return True
    msg = str(exc).upper()
    return any(
        token in msg
        for token in (
            "503",
            "UNAVAILABLE",
            "429",
            "RESOURCE_EXHAUSTED",
            "404",
            "NOT_FOUND",
            "NOT FOUND",
            "TIMEOUT",
            "TIMED OUT",
        )
    )


def _call_groq(message_text: str, api_key: str, received_at: str) -> dict[str, Any]:
    for groq_model in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
        try:
            resp = httpx.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
                json={
                    "model": groq_model,
                    "temperature": 0.1,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {
                            "role": "system",
                            "content": SYSTEM_PROMPT + "\n\nReturn ONLY a valid JSON object matching the schema.",
                        },
                        {"role": "user", "content": f"Received At: {received_at}\nMessage:\n{message_text}"},
                    ],
                },
                timeout=30.0,
            )
        except httpx.TimeoutException as exc:
            logger.warning("Groq model %s timed out (%s); trying next.", groq_model, exc)
            continue
        if resp.status_code in (429, 503, 404):
            logger.warning("Groq model %s returned %s; trying next.", groq_model, resp.status_code)
            continue
        if resp.status_code >= 400:
            raise RuntimeError(f"Groq API error ({resp.status_code}): {resp.text[:200]}")
        data = resp.json()
        logger.info("Analysis succeeded using Groq fallback model: %s", groq_model)
        return json.loads(data["choices"][0]["message"]["content"])
    raise RuntimeError("All Groq fallback models failed.")


def _call_gemini(message_text: str, api_key: str, model: str, received_at: str) -> dict[str, Any]:
    cleaned_key = (api_key or "").strip().strip('"').strip("'").strip()
    if not cleaned_key or cleaned_key == "your_gemini_api_key_here" or cleaned_key == "your_api_key_here":
        raise RuntimeError("GEMINI_API_KEY is not configured")

    client = genai.Client(api_key=cleaned_key)
    models_to_try = _build_gemini_model_chain(model)

    last_exc: Optional[Exception] = None
    response = None
    succeeded_model: Optional[str] = None
    for candidate_model in models_to_try:
        try:
            if candidate_model.startswith("gemma"):
                prompt_text = (
                    f"{SYSTEM_PROMPT}\n\n"
                    f"Return ONLY valid JSON with keys: {', '.join(JSON_SCHEMA['required'])}.\n"
                    f"Received At: {received_at}\nMessage:\n{message_text}"
                )
                response = client.models.generate_content(
                    model=candidate_model,
                    contents=prompt_text,
                    config=types.GenerateContentConfig(temperature=0.1),
                )
            else:
                response = client.models.generate_content(
                    model=candidate_model,
                    contents=f"Received At: {received_at}\nMessage:\n{message_text}",
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT,
                        response_mime_type="application/json",
                        response_schema=_GeminiAnalysisSchema,
                        temperature=0.1,
                    ),
                )
            succeeded_model = candidate_model
            break
        except Exception as exc:
            last_exc = exc
            if _is_retryable_model_error(exc):
                logger.warning("Model %s failed (%s); trying next fallback model.", candidate_model, str(exc)[:120])
                continue
            raise

    if response is None:
        if settings.groq_api_key:
            logger.warning("All Gemini models failed; falling back to Groq.")
            return _call_groq(message_text, settings.groq_api_key, received_at)
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("No Gemini model succeeded.")

    logger.info("Analysis succeeded using Gemini model: %s", succeeded_model)

    text = getattr(response, "text", None)
    if not text:
        raise RuntimeError("Gemini returned an empty response")
    cleaned_text = text.strip()
    if cleaned_text.startswith("```"):
        cleaned_text = cleaned_text.strip("`")
        if cleaned_text.startswith("json"):
            cleaned_text = cleaned_text[4:].strip()
    return json.loads(cleaned_text)


def _build_enriched_prompt(
    message_text: str,
    received_at: str,
    thread_history: Optional[list[dict[str, Any]]] = None,
    few_shot_examples: Optional[list[dict[str, str]]] = None,
    knowledge_snippets: Optional[list[dict[str, str]]] = None,
) -> str:
    sections: list[str] = [f"Received At: {received_at}"]
    if thread_history:
        history_lines = []
        for item in thread_history[-4:]:
            sender = item.get("name") or item.get("email") or "Sender"
            body = (item.get("message") or "")[:300]
            history_lines.append(f"- [{item.get('createdAt', '')}] {sender}: {body}")
        sections.append("Prior Thread Context:\n" + "\n".join(history_lines))
    if knowledge_snippets:
        kb_lines = [f"- {s['title']}: {s['content']}" for s in knowledge_snippets]
        sections.append("Relevant Company Knowledge:\n" + "\n".join(kb_lines))
    if few_shot_examples:
        ex_lines = [
            f"- Category: {ex['category']} | Customer: {ex['message'][:150]} -> Approved Reply: {ex['approvedReply']}"
            for ex in few_shot_examples[:3]
        ]
        sections.append("Recent Operator-Approved Reply Examples:\n" + "\n".join(ex_lines))
    sections.append(f"Message:\n{message_text}")
    return "\n\n".join(sections)


def analyze_with_llm(
    message_text: str,
    llm_client: Optional[Callable[[str], dict[str, Any]]] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    received_at: Optional[str] = None,
    thread_history: Optional[list[dict[str, Any]]] = None,
    few_shot_examples: Optional[list[dict[str, str]]] = None,
    knowledge_snippets: Optional[list[dict[str, str]]] = None,
) -> dict[str, Any]:
    if not isinstance(message_text, str) or not message_text.strip():
        raise ValueError("Message text is required")

    ts = received_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    enriched_prompt = _build_enriched_prompt(
        message_text,
        ts,
        thread_history=thread_history,
        few_shot_examples=few_shot_examples,
        knowledge_snippets=knowledge_snippets,
    )

    if llm_client is not None:
        parsed = llm_client(message_text)
    else:
        chosen_provider = (provider or settings.llm_provider or "openai").lower()
        chosen_key = api_key if api_key is not None else settings.llm_api_key
        if chosen_provider == "gemini":
            chosen_model = model or settings.llm_model or "gemini-3.5-flash-lite"
            parsed = _call_gemini(enriched_prompt, chosen_key, chosen_model, ts)
        else:
            chosen_model = model or settings.llm_model or "gpt-4o-mini"
            parsed = _call_openai(enriched_prompt, chosen_key, chosen_model, ts)

    return validate_analysis(parsed, message_text)


def analyze_message_sync(
    msg_id: int,
    message_text: str,
    db: MessageDatabase,
    llm_client: Optional[Callable[[str], dict[str, Any]]] = None,
    received_at: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Run immediate analysis on a stored message; mark Analysis failed on error."""
    try:
        record = db.get_message_by_id(msg_id) or {}
        thread_id = record.get("threadId") or ""
        thread_history = db.get_thread_history(thread_id, exclude_msg_id=msg_id, limit=4) if thread_id else []
        few_shot_examples = db.get_recent_approved_examples(limit=3)
        knowledge_snippets = lookup_knowledge(message_text, top_k=3)
        analysis = analyze_with_llm(
            message_text,
            llm_client=llm_client,
            received_at=received_at,
            thread_history=thread_history,
            few_shot_examples=few_shot_examples,
            knowledge_snippets=knowledge_snippets,
        )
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