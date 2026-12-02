from __future__ import annotations

import re
from typing import Any

CATEGORIES = [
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

PRIORITIES = ["Low", "Medium", "High"]
SENTIMENTS = ["Positive", "Neutral", "Negative"]

REVIEW_TRIGGER_PATTERN = re.compile(
    r"\b(lawsuit|legal|lawyer|attorney|sue|court|dispute|chargeback|refund|"
    r"cancel\s+(?:my|our|the)\s+order|cancellation|outage|down|stopped\s+working|"
    r"unacceptable|damaged|defective)\b",
    re.IGNORECASE,
)

VAGUE_ONLY_PATTERN = re.compile(
    r"^(did you check (that|this|it)\??|check (this|that|it)\.?|please check\.?|any update\??|following up\.?|hi|hello|thanks\.?)$",
    re.IGNORECASE,
)

URGENCY_BOOST_PATTERN = re.compile(
    r"\b(as soon as possible|asap|urgent|urgently|immediately|by today|eod|end of day)\b",
    re.IGNORECASE,
)


CATEGORY_SYNONYMS = {
    "quotation_received": "Quotation received",
    "quotation_follow_up": "Quotation received",
    "quotation_followup": "Quotation received",
    "quotation_review": "Quotation received",
    "quote_received": "Quotation received",
    "quote_review": "Quotation received",
    "quote_follow_up": "Quotation received",
    "request_for_quotation": "Request for quotation",
    "quote_request": "Request for quotation",
    "rfq": "Request for quotation",
    "pricing_request": "Request for quotation",
    "pricing_negotiation": "Request for quotation",
    "support_request": "Support request",
    "support_issue": "Support request",
    "technical_support": "Support request",
    "help_request": "Support request",
    "complaint": "Complaint",
    "refund_request": "Complaint",
    "billing_dispute": "Complaint",
    "meeting_request": "Meeting request",
    "schedule_meeting": "Meeting request",
    "call_request": "Meeting request",
    "demo_request": "Meeting request",
    "order_update": "Order update",
    "order_inquiry": "Order update",
    "order_status": "Order update",
    "shipping_update": "Order update",
    "delivery_update": "Order update",
    "payment_follow_up": "Payment follow-up",
    "payment_followup": "Payment follow-up",
    "payment_update": "Payment follow-up",
    "invoice_follow_up": "Payment follow-up",
    "invoice_followup": "Payment follow-up",
    "billing": "Payment follow-up",
    "urgent_escalation": "Urgent escalation",
    "escalation": "Urgent escalation",
    "outage": "Urgent escalation",
    "critical_issue": "Urgent escalation",
    "general_inquiry": "General inquiry",
    "general_followup": "General inquiry",
    "general_follow_up": "General inquiry",
    "inquiry": "General inquiry",
    "unclear": "Unclear",
    "ambiguous": "Unclear",
    "unknown": "Unclear",
}


def _normalize_category(raw_category: Any) -> tuple[str, bool]:
    if not isinstance(raw_category, str) or not raw_category.strip():
        raise ValueError("category must be a non-empty string")
    if raw_category in CATEGORIES:
        return raw_category, False
    key = re.sub(r"[\s\-/]+", "_", raw_category.strip().lower()).strip("_")
    if key in CATEGORY_SYNONYMS:
        return CATEGORY_SYNONYMS[key], False
    return "Unclear", True


def _is_non_empty_str(val: Any) -> bool:
    return isinstance(val, str) and len(val.strip()) > 0


def validate_analysis(raw: Any, original_message: str = "") -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Analysis output must be a JSON object")

    category, mapped_to_unclear = _normalize_category(raw.get("category"))

    priority = raw.get("priority")
    if priority not in PRIORITIES:
        raise ValueError(f"Invalid priority: {priority}")

    sentiment = raw.get("sentiment")
    if sentiment not in SENTIMENTS:
        raise ValueError(f"Invalid sentiment: {sentiment}")

    recommended_action = raw.get("recommendedAction")
    if not _is_non_empty_str(recommended_action):
        raise ValueError("recommendedAction must be a non-empty string")

    suggested_reply = raw.get("suggestedReply")
    raw_replies = raw.get("suggestedReplies")
    suggested_replies: list[str] = []
    if isinstance(raw_replies, list):
        suggested_replies = [
            str(r).strip() for r in raw_replies if _is_non_empty_str(r)
        ][:4]

    if not _is_non_empty_str(suggested_reply):
        if suggested_replies:
            suggested_reply = suggested_replies[0]
        else:
            raise ValueError("suggestedReply must be a non-empty string")
    elif not suggested_replies:
        suggested_replies = [suggested_reply.strip()]

    review_required = raw.get("reviewRequired")
    if not isinstance(review_required, bool):
        raise ValueError("reviewRequired must be a boolean")

    review_reason = raw.get("reviewReason")
    if not isinstance(review_reason, str):
        raise ValueError("reviewReason must be a string")

    details = raw.get("details")
    if not isinstance(details, list):
        raise ValueError("details must be a list")

    normalized_details: list[dict[str, str]] = []
    for item in details:
        if (
            not isinstance(item, dict)
            or not _is_non_empty_str(item.get("label"))
            or not _is_non_empty_str(item.get("value"))
        ):
            raise ValueError("Each detail must have non-empty label and value strings")
        normalized_details.append(
            {"label": item["label"].strip(), "value": item["value"].strip()}
        )

    # Structured entities (names, dates with raw_text + resolved_date, requested_actions)
    raw_entities = raw.get("extractedEntities")
    if not isinstance(raw_entities, dict):
        raw_entities = {}

    names = [
        str(n).strip() for n in raw_entities.get("names", []) if _is_non_empty_str(n)
    ]
    requested_actions = [
        str(a).strip()
        for a in raw_entities.get("requestedActions", [])
        if _is_non_empty_str(a)
    ]
    dates: list[dict[str, Any]] = []
    for d in raw_entities.get("dates", []):
        if isinstance(d, dict) and _is_non_empty_str(d.get("raw_text")):
            resolved = d.get("resolved_date")
            dates.append(
                {
                    "raw_text": d["raw_text"].strip(),
                    "resolved_date": resolved.strip()
                    if isinstance(resolved, str) and resolved.strip()
                    else None,
                }
            )

    missing_info = [
        str(m).strip()
        for m in raw.get("missingInformation", [])
        if _is_non_empty_str(m)
    ]

    review_reason_clean = review_reason.strip()
    is_vague = bool(
        original_message and VAGUE_ONLY_PATTERN.match(original_message.strip())
    )

    if category in ("Unclear", "Complaint", "Urgent escalation") or is_vague or mapped_to_unclear:
        review_required = True
        if not review_reason_clean:
            review_reason_clean = (
                "The message does not include enough detail to identify the requested action."
                if (category == "Unclear" or is_vague)
                else "This message requires human review before sending a response."
            )
        if (category == "Unclear" or is_vague) and not missing_info:
            missing_info.append(
                "Specific context, reference number, or requested action is missing."
            )

    if original_message and REVIEW_TRIGGER_PATTERN.search(original_message):
        review_required = True
        if not review_reason_clean:
            review_reason_clean = "The message mentions a sensitive issue or urgent disruption requiring human review."

    if review_required and not review_reason_clean:
        review_reason_clean = "Human review is required before responding."

    if priority == "Medium" and original_message and URGENCY_BOOST_PATTERN.search(original_message):
        priority = "High"

    return {
        "category": category,
        "priority": priority,
        "sentiment": sentiment,
        "recommendedAction": recommended_action.strip(),
        "details": normalized_details,
        "extractedEntities": {
            "names": names,
            "dates": dates,
            "requestedActions": requested_actions,
        },
        "missingInformation": missing_info if review_required else [],
        "suggestedReply": suggested_reply.strip(),
        "suggestedReplies": suggested_replies,
        "reviewRequired": review_required,
        "reviewReason": review_reason_clean if review_required else "",
    }
