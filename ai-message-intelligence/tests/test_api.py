from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from google.genai.errors import APIError

from app.analyzer import MessageAnalyzer
from app.main import app, get_analyzer
from app.schemas import (
    ExtractedDate,
    ExtractedEntities,
    IntentEnum,
    MessageAnalysisResponse,
    RecommendedActionEnum,
    SentimentEnum,
    UrgencyEnum,
)


def _mock_genai_client(parsed_response: MessageAnalysisResponse) -> MagicMock:
    client = MagicMock()
    client.models.generate_content.return_value = SimpleNamespace(
        text=parsed_response.model_dump_json()
    )
    return client


def test_health_endpoint() -> None:
    client = TestClient(app)
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert isinstance(body["model"], str) and len(body["model"]) > 0


def test_analyze_message_valid_quotation() -> None:
    expected = MessageAnalysisResponse(
        intent=IntentEnum.quotation_review,
        sentiment=SentimentEnum.neutral,
        urgency=UrgencyEnum.low,
        confidence=0.95,
        extracted_entities=ExtractedEntities(
            names=[],
            dates=[ExtractedDate(raw_text="next week", resolved_date="2026-12-08", is_deadline=False)],
            requested_actions=[],
        ),
        recommended_action=RecommendedActionEnum.schedule_follow_up_reminder,
        suggested_replies=[
            "Thank you for confirming receipt of the quotation. We look forward to hearing from you next week.",
            "Thanks for the update. Please let us know if your management team needs any additional details.",
            "We appreciate you reviewing our proposal. Should we schedule a brief call next week to answer questions?",
        ],
        needs_human_review=False,
        missing_information=[],
        reasoning="The sender confirmed receipt of the quotation and plans to follow up next week.",
    )

    mock_analyzer = MessageAnalyzer(client=_mock_genai_client(expected), model="gemini-3.8-flash")
    app.dependency_overrides[get_analyzer] = lambda: mock_analyzer
    try:
        client = TestClient(app)
        res = client.post(
            "/analyze-message",
            json={
                "message_text": "Hi, we received your quotation. We will discuss with our management and get back to you next week.",
                "channel": "email",
                "received_at": "2026-12-01T10:00:00Z",
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["intent"] == "quotation_review"
        assert data["recommended_action"] == "schedule_follow_up_reminder"
        assert data["needs_human_review"] is False
        assert data["extracted_entities"]["dates"][0]["resolved_date"] == "2026-12-08"
        assert data["extracted_entities"]["dates"][0]["is_deadline"] is False
        assert len(data["suggested_replies"]) == 3
    finally:
        app.dependency_overrides.clear()


def test_guardrail_overrides_low_confidence_or_vague_message() -> None:
    llm_output = MessageAnalysisResponse(
        intent=IntentEnum.general_followup,
        sentiment=SentimentEnum.neutral,
        urgency=UrgencyEnum.low,
        confidence=0.52,
        extracted_entities=ExtractedEntities(),
        recommended_action=RecommendedActionEnum.schedule_follow_up_reminder,
        suggested_replies=[
            "Could you clarify which order or quote you are asking about?",
            "Thanks for checking in—which reference number should we review?",
            "Could you share a bit more context on what you need checked?",
        ],
        needs_human_review=False,
        missing_information=[],
        reasoning="Ambiguous short follow-up.",
    )

    mock_analyzer = MessageAnalyzer(client=_mock_genai_client(llm_output), model="gemini-3.8-flash")
    app.dependency_overrides[get_analyzer] = lambda: mock_analyzer
    try:
        client = TestClient(app)
        res = client.post("/analyze-message", json={"message_text": "Did you check that?"})
        assert res.status_code == 200
        data = res.json()
        assert data["needs_human_review"] is True
        assert data["recommended_action"] == "route_to_human_review"
        assert len(data["missing_information"]) >= 1
        assert data["suggested_replies"] == llm_output.suggested_replies
    finally:
        app.dependency_overrides.clear()


def test_generic_names_filtered_and_human_review_forces_clarifying_reply() -> None:
    llm_output = MessageAnalysisResponse(
        intent=IntentEnum.support_or_complaint,
        sentiment=SentimentEnum.frustrated,
        urgency=UrgencyEnum.high,
        confidence=0.92,
        extracted_entities=ExtractedEntities(
            names=["Sarah Jenkins", "management", "team"],
            dates=[ExtractedDate(raw_text="today", resolved_date="2026-12-01", is_deadline=True)],
            requested_actions=["Replace damaged monitors"],
        ),
        recommended_action=RecommendedActionEnum.escalate_urgent_complaint,
        suggested_replies=[
            "We will replace your monitors tomorrow.",
            "Our team is shipping replacements today.",
            "We apologize for the damaged monitors.",
        ],
        needs_human_review=True,
        missing_information=[],
        reasoning="Damaged delivery reported with high urgency.",
    )

    mock_analyzer = MessageAnalyzer(client=_mock_genai_client(llm_output), model="gemini-3.8-flash")
    app.dependency_overrides[get_analyzer] = lambda: mock_analyzer
    try:
        client = TestClient(app)
        res = client.post(
            "/analyze-message",
            json={"message_text": "Order #77420 arrived today with damaged monitors."},
        )
        assert res.status_code == 200
        data = res.json()
        assert data["extracted_entities"]["names"] == ["Sarah Jenkins"]
        assert data["needs_human_review"] is True
        assert data["suggested_replies"] == llm_output.suggested_replies
    finally:
        app.dependency_overrides.clear()


def test_empty_and_too_long_message_validation() -> None:
    client = TestClient(app)

    res_empty = client.post("/analyze-message", json={"message_text": ""})
    assert res_empty.status_code == 422

    res_blank = client.post("/analyze-message", json={"message_text": "   "})
    assert res_blank.status_code == 422

    res_long = client.post("/analyze-message", json={"message_text": "x" * 5001})
    assert res_long.status_code == 422


def test_gemini_timeout_returns_504() -> None:
    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = TimeoutError("Timed out")

    mock_analyzer = MessageAnalyzer(client=mock_client, model="gemini-3.8-flash")
    app.dependency_overrides[get_analyzer] = lambda: mock_analyzer
    try:
        client = TestClient(app)
        res = client.post("/analyze-message", json={"message_text": "Please send invoice copy."})
        assert res.status_code == 504
    finally:
        app.dependency_overrides.clear()


def test_gemini_api_error_returns_502() -> None:
    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = APIError(
        code=429, response_json={"error": {"message": "Quota exceeded"}}
    )

    mock_analyzer = MessageAnalyzer(client=mock_client, model="gemini-3.8-flash")
    app.dependency_overrides[get_analyzer] = lambda: mock_analyzer
    try:
        client = TestClient(app)
        res = client.post("/analyze-message", json={"message_text": "Please send invoice copy."})
        assert res.status_code == 502
    finally:
        app.dependency_overrides.clear()