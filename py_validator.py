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


def _is_non_empty_str(val: Any) -> bool:
    return isinstance(val, str) and len(val.strip()) > 0


def validate_analysis(raw: Any, original_message: str = "") -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Analysis output must be a JSON object")

    category = raw.get("category")
    if category not in CATEGORIES:
        raise ValueError(f"Invalid category: {category}")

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
    if not _is_non_empty_str(suggested_reply):
        raise ValueError("suggestedReply must be a non-empty string")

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
        if not isinstance(item, dict) or not _is_non_empty_str(item.get("label")) or not _is_non_empty_str(item.get("value")):
            raise ValueError("Each detail must have non-empty label and value strings")
        normalized_details.append({"label": item["label"].strip(), "value": item["value"].strip()})

    raw_entities = raw.get("extractedEntities")
    if not isinstance(raw_entities, dict):
        raw_entities = {}

    names = [str(n).strip() for n in raw_entities.get("names", []) if _is_non_empty_str(n)]
    requested_actions = [
        str(a).strip() for a in raw_entities.get("requestedActions", []) if _is_non_empty_str(a)
    ]
    dates: list[dict[str, Any]] = []
    for d in raw_entities.get("dates", []):
        if isinstance(d, dict) and _is_non_empty_str(d.get("raw_text")):
            resolved = d.get("resolved_date")
            dates.append(
                {
                    "raw_text": d["raw_text"].strip(),
                    "resolved_date": resolved.strip() if isinstance(resolved, str) and resolved.strip() else None,
                }
            )

    missing_info = [
        str(m).strip() for m in raw.get("missingInformation", []) if _is_non_empty_str(m)
    ]

    review_reason_clean = review_reason.strip()
    is_vague = bool(original_message and VAGUE_ONLY_PATTERN.match(original_message.strip()))

    if category in ("Unclear", "Complaint", "Urgent escalation") or is_vague:
        review_required = True
        if not review_reason_clean:
            review_reason_clean = (
                "The message does not include enough detail to identify the requested action."
                if (category == "Unclear" or is_vague)
                else "This message requires human review before sending a response."
            )
        if (category == "Unclear" or is_vague) and not missing_info:
            missing_info.append("Specific context, reference number, or requested action is missing.")

    if original_message and REVIEW_TRIGGER_PATTERN.search(original_message):
        review_required = True
        if not review_reason_clean:
            review_reason_clean = "The message mentions a sensitive issue or urgent disruption requiring human review."

    if review_required and not review_reason_clean:
        review_reason_clean = "Human review is required before responding."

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
        "reviewRequired": review_required,
        "reviewReason": review_reason_clean if review_required else "",
    }
