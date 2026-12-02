from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import APIError

from app.prompts import SYSTEM_PROMPT, build_user_prompt
from app.schemas import (
    AnalyzeMessageRequest,
    IntentEnum,
    MessageAnalysisResponse,
    RecommendedActionEnum,
    UrgencyEnum,
)

# Load .env from project directory or parent workspace if present
_PROJECT_ENV = Path(__file__).resolve().parent.parent / ".env"
_PARENT_ENV = Path(__file__).resolve().parent.parent.parent / ".env"
if _PROJECT_ENV.exists():
    load_dotenv(_PROJECT_ENV)
elif _PARENT_ENV.exists():
    load_dotenv(_PARENT_ENV)
else:
    load_dotenv()

_CLEAR_SHORT_ACTIONS = re.compile(
    r"\b(cancel|refund|help|urgent|broken|down|outage|invoice|quote|quotation|meeting|call|order)\b",
    re.IGNORECASE,
)
_VAGUE_ONLY_PATTERN = re.compile(
    r"^(did you check (that|this|it)\??|check (this|that|it)\.?|please check\.?|any update\??|following up\.?|hi|hello|thanks\.?)$",
    re.IGNORECASE,
)
_SENSITIVE_REVIEW_PATTERN = re.compile(
    r"\b(lawsuit|legal|lawyer|attorney|sue|court|dispute|chargeback|refund|cancel|outage|down|unacceptable)\b",
    re.IGNORECASE,
)
_URGENCY_BOOST_PATTERN = re.compile(
    r"\b(as soon as possible|asap|urgent|urgently|immediately|by today|eod)\b",
    re.IGNORECASE,
)
_GENERIC_NAMES = {
    "management",
    "team",
    "support",
    "accounting",
    "operations",
    "procurement",
    "staff",
    "sales",
    "client",
    "customer",
}

_INTENT_SYNONYMS = {
    "quotation_review": "quotation_review",
    "quotation_received": "quotation_review",
    "quotation_follow_up": "quotation_review",
    "quotation_followup": "quotation_review",
    "quote_review": "quotation_review",
    "pricing_negotiation": "pricing_negotiation",
    "request_for_quotation": "pricing_negotiation",
    "rfq": "pricing_negotiation",
    "order_or_payment": "order_or_payment",
    "order_inquiry": "order_or_payment",
    "order_update": "order_or_payment",
    "payment_update": "order_or_payment",
    "payment_follow_up": "order_or_payment",
    "meeting_request": "meeting_request",
    "support_or_complaint": "support_or_complaint",
    "support_issue": "support_or_complaint",
    "support_request": "support_or_complaint",
    "complaint": "support_or_complaint",
    "urgent_escalation": "support_or_complaint",
    "general_followup": "general_followup",
    "general_follow_up": "general_followup",
    "general_inquiry": "general_followup",
    "unclear": "unclear",
}


def _normalize_raw_payload(raw_text: str) -> dict:
    data = json.loads(raw_text)
    if isinstance(data, dict) and isinstance(data.get("intent"), str):
        key = re.sub(r"[\s\-/]+", "_", data["intent"].strip().lower()).strip("_")
        if key in _INTENT_SYNONYMS:
            data["intent"] = _INTENT_SYNONYMS[key]
        else:
            data["intent"] = "unclear"
            data["needs_human_review"] = True
    return data


class AnalyzerUpstreamError(Exception):
    """Raised when the upstream Gemini API fails or returns an invalid response."""


class AnalyzerTimeoutError(Exception):
    """Raised when the upstream Gemini API times out."""


def get_active_model() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-3.8-flash")


def _default_received_at(received_at: Optional[str]) -> str:
    if received_at and received_at.strip():
        return received_at.strip()
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _is_vague_or_incomplete(message_text: str) -> bool:
    cleaned = message_text.strip()
    if _VAGUE_ONLY_PATTERN.match(cleaned):
        return True
    words = [w for w in cleaned.split() if w]
    if len(words) < 4 and not _CLEAR_SHORT_ACTIONS.search(cleaned):
        return True
    return False


def apply_safety_guardrails(
    analysis: MessageAnalysisResponse,
    message_text: str,
) -> MessageAnalysisResponse:
    """Apply deterministic post-processing guardrails to LLM structured output."""
    filtered_names = [
        name
        for name in analysis.extracted_entities.names
        if name.strip() and name.strip().lower() not in _GENERIC_NAMES
    ]
    cleaned_entities = analysis.extracted_entities.model_copy(update={"names": filtered_names})

    vague = _is_vague_or_incomplete(message_text)
    low_confidence = analysis.confidence < 0.65
    is_unclear = analysis.intent == IntentEnum.unclear

    if low_confidence or is_unclear or vague:
        missing = list(analysis.missing_information)
        if not missing:
            missing.append("Specific context, reference number, or requested action is missing.")

        return analysis.model_copy(
            update={
                "extracted_entities": cleaned_entities,
                "needs_human_review": True,
                "recommended_action": RecommendedActionEnum.route_to_human_review,
                "missing_information": missing,
                "suggested_replies": list(analysis.suggested_replies),
            }
        )

    needs_review = analysis.needs_human_review
    if (
        analysis.urgency in (UrgencyEnum.critical, UrgencyEnum.high)
        and analysis.intent == IntentEnum.support_or_complaint
    ) or _SENSITIVE_REVIEW_PATTERN.search(message_text):
        needs_review = True

    replies = list(analysis.suggested_replies)

    urgency = analysis.urgency
    if urgency == UrgencyEnum.medium and _URGENCY_BOOST_PATTERN.search(message_text):
        urgency = UrgencyEnum.high

    return analysis.model_copy(
        update={
            "urgency": urgency,
            "extracted_entities": cleaned_entities,
            "needs_human_review": needs_review,
            "suggested_replies": replies,
        }
    )


class MessageAnalyzer:
    """Analyzes incoming business messages using Google GenAI Structured Outputs."""

    def __init__(
        self,
        client: Optional[genai.Client] = None,
        model: Optional[str] = None,
    ) -> None:
        self.model = model or get_active_model()
        self._client = client

    def _get_client(self) -> genai.Client:
        if self._client is not None:
            return self._client
        raw_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
        api_key = raw_key.strip().strip('"').strip("'").strip()
        if not api_key or api_key == "your_gemini_api_key_here":
            raise AnalyzerUpstreamError("GEMINI_API_KEY is not configured.")
        self._client = genai.Client(api_key=api_key)
        return self._client

    def analyze(self, request: AnalyzeMessageRequest) -> MessageAnalysisResponse:
        client = self._get_client()
        received_at = _default_received_at(request.received_at)
        channel = request.channel or "email"
        user_prompt = build_user_prompt(
            message_text=request.message_text,
            channel=channel,
            sender_name=request.sender_name,
            received_at=received_at,
        )

        try:
            response = client.models.generate_content(
                model=self.model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    response_schema=MessageAnalysisResponse,
                    temperature=0.1,
                ),
            )
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise AnalyzerTimeoutError("Gemini API request timed out.") from exc
        except APIError as exc:
            raise AnalyzerUpstreamError(f"Gemini API error: {exc}") from exc
        except Exception as exc:
            raise AnalyzerUpstreamError(f"Unexpected analysis failure: {exc}") from exc

        raw_text = getattr(response, "text", None)
        if not raw_text:
            raise AnalyzerUpstreamError("Gemini response did not contain a valid JSON payload.")

        try:
            normalized = _normalize_raw_payload(raw_text)
            parsed = MessageAnalysisResponse.model_validate(normalized)
        except Exception as exc:
            raise AnalyzerUpstreamError(f"Invalid structured output from Gemini: {exc}") from exc

        return apply_safety_guardrails(parsed, request.message_text)