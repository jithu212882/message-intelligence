from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class IntentEnum(str, Enum):
    quotation_review = "quotation_review"
    pricing_negotiation = "pricing_negotiation"
    order_or_payment = "order_or_payment"
    meeting_request = "meeting_request"
    support_or_complaint = "support_or_complaint"
    general_followup = "general_followup"
    unclear = "unclear"


class SentimentEnum(str, Enum):
    positive = "positive"
    neutral = "neutral"
    negative = "negative"
    frustrated = "frustrated"


class UrgencyEnum(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class RecommendedActionEnum(str, Enum):
    schedule_follow_up_reminder = "schedule_follow_up_reminder"
    send_quotation_or_pricing = "send_quotation_or_pricing"
    schedule_meeting = "schedule_meeting"
    escalate_to_support = "escalate_to_support"
    escalate_urgent_complaint = "escalate_urgent_complaint"
    confirm_payment_or_order = "confirm_payment_or_order"
    request_clarification = "request_clarification"
    route_to_human_review = "route_to_human_review"


class ExtractedDate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw_text: str = Field(..., description="Exact date or timeframe phrase from the message.")
    resolved_date: Optional[str] = Field(
        None,
        description="ISO YYYY-MM-DD date if deterministically calculable from received_at, otherwise null.",
    )
    is_deadline: bool = Field(
        False,
        description="True if the date or timeframe represents a hard deadline or due date.",
    )


class ExtractedEntities(BaseModel):
    model_config = ConfigDict(extra="forbid")

    names: list[str] = Field(
        default_factory=list,
        description="Explicitly named people or organizations only (exclude generic nouns like management or team).",
    )
    dates: list[ExtractedDate] = Field(
        default_factory=list,
        description="Date or timeframe expressions with optional resolved ISO dates and deadline flag.",
    )
    requested_actions: list[str] = Field(
        default_factory=list,
        description="Concise, verb-first items reflecting only explicit requests in the message.",
    )


class MessageAnalysisResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: IntentEnum
    sentiment: SentimentEnum
    urgency: UrgencyEnum
    confidence: float = Field(..., ge=0.0, le=1.0)
    extracted_entities: ExtractedEntities
    recommended_action: RecommendedActionEnum
    suggested_replies: list[str] = Field(
        ...,
        min_length=3,
        max_length=4,
        description="3 to 4 distinct, concise, professional draft replies matched to recommended_action and sentiment.",
    )
    needs_human_review: bool
    missing_information: list[str] = Field(
        default_factory=list,
        description="Specific details missing or ambiguous in the message.",
    )
    reasoning: str = Field(..., description="1-sentence justification for the classification.")


class AnalyzeMessageRequest(BaseModel):
    message_text: str = Field(
        ...,
        min_length=1,
        max_length=5000,
        description="Incoming business message body.",
    )
    channel: Optional[Literal["email", "whatsapp", "slack", "ticket"]] = Field(
        default="email",
        description="Source communication channel.",
    )
    sender_name: Optional[str] = Field(
        default=None,
        description="Optional sender display name.",
    )
    received_at: Optional[str] = Field(
        default=None,
        description="ISO 8601 timestamp when the message was received; defaults to current UTC time.",
    )


class HealthResponse(BaseModel):
    status: str
    model: str