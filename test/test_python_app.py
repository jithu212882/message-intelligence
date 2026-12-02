from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from main import create_app
from py_db import MessageDatabase
from py_llm import analyze_message_sync, analyze_with_llm, analyze_with_retry
from py_validator import validate_analysis


def test_valid_message_immediate_analysis_and_entities() -> None:
    db = MessageDatabase(":memory:")

    def mock_llm(_text: str) -> dict:
        return {
            "category": "Quotation received",
            "priority": "Low",
            "sentiment": "Positive",
            "recommendedAction": "Send a polite acknowledgement.",
            "details": [{"label": "Order number", "value": "10234"}],
            "extractedEntities": {
                "names": ["ABC Traders"],
                "dates": [{"raw_text": "next week", "resolved_date": "2026-12-08"}],
                "requestedActions": ["Review quotation"],
            },
            "missingInformation": [],
            "suggestedReply": "Thank you for confirming receipt of the quotation.",
            "reviewRequired": False,
            "reviewReason": "",
        }

    app = create_app(db=db, admin_password="secret", demo_mode=False, llm_client=mock_llm)
    client = TestClient(app)

    res = client.post(
        "/messages",
        json={
            "name": "Alice",
            "email": "alice@example.com",
            "message": "Thank you, we received your quotation for Order #10234.",
        },
    )
    assert res.status_code == 201
    created = res.json()
    assert created["status"] == "New"

    list_res = client.get("/admin/messages", headers={"x-admin-password": "secret"})
    assert list_res.status_code == 200
    assert list_res.json()["counts"]["new"] == 1

    detail = client.get(f"/admin/messages/{created['id']}", headers={"x-admin-password": "secret"})
    assert detail.status_code == 200
    msg = detail.json()["message"]
    assert msg["status"] == "New"
    assert msg["category"] == "Quotation received"
    assert msg["extractedEntities"]["names"] == ["ABC Traders"]
    assert msg["extractedEntities"]["dates"][0]["resolved_date"] == "2026-12-08"

    patch_res = client.patch(
        f"/admin/messages/{created['id']}",
        headers={"x-admin-password": "secret"},
        json={"status": "Replied", "editedReply": "Final reply.", "actionCompleted": True},
    )
    assert patch_res.status_code == 200
    updated = patch_res.json()["message"]
    assert updated["status"] == "Replied"
    assert updated["actionCompleted"] is True
    assert updated["repliedAt"] != ""
    db.close()


def test_failed_analysis_sets_analysis_failed_and_supports_retry() -> None:
    db = MessageDatabase(":memory:")
    should_fail = True

    def flaky_llm(_text: str) -> dict:
        if should_fail:
            raise RuntimeError("LLM API error (429): You have no credits remaining.")
        return {
            "category": "General inquiry",
            "priority": "Low",
            "sentiment": "Neutral",
            "recommendedAction": "Reply with requested info.",
            "details": [],
            "extractedEntities": {"names": [], "dates": [], "requestedActions": []},
            "missingInformation": [],
            "suggestedReply": "Thank you for your message.",
            "reviewRequired": False,
            "reviewReason": "",
        }

    app = create_app(db=db, admin_password="secret", demo_mode=True, llm_client=flaky_llm)
    client = TestClient(app)

    res = client.post(
        "/messages",
        json={"name": "Bob", "email": "bob@example.com", "message": "Hello, checking on our account."},
    )
    assert res.status_code == 201
    created = res.json()
    assert created["status"] == "Analysis failed"

    detail = client.get(f"/admin/messages/{created['id']}").json()["message"]
    assert "429" in detail["errorMessage"]

    should_fail = False
    retry_res = client.post(f"/admin/messages/{created['id']}/retry")
    assert retry_res.status_code == 200
    retried = retry_res.json()["message"]
    assert retried["status"] == "New"
    assert retried["errorMessage"] == ""
    db.close()


def test_empty_and_too_long_message_rejected() -> None:
    db = MessageDatabase(":memory:")
    app = create_app(db=db, admin_password="secret", max_message_length=100)
    client = TestClient(app)

    res_empty = client.post(
        "/messages",
        json={"name": "Alice", "email": "alice@example.com", "message": "   "},
    )
    assert res_empty.status_code == 400

    res_long = client.post(
        "/messages",
        json={"name": "Alice", "email": "alice@example.com", "message": "a" * 120},
    )
    assert res_long.status_code == 400
    db.close()


def test_auth_required_when_demo_mode_false() -> None:
    db = MessageDatabase(":memory:")
    msg = db.create_message("Bob", "bob@example.com", "Hello there.")
    app = create_app(db=db, admin_password="secret", demo_mode=False)
    client = TestClient(app)

    cfg = client.get("/config")
    assert cfg.status_code == 200
    assert cfg.json() == {"demoMode": False}

    assert client.get("/admin/messages").status_code == 401
    assert client.get(f"/admin/messages/{msg['id']}").status_code == 401
    assert client.patch(f"/admin/messages/{msg['id']}", json={"status": "Replied"}).status_code == 401
    db.close()


def test_demo_mode_true_allows_admin_routes_without_auth() -> None:
    db = MessageDatabase(":memory:")
    msg = db.create_message("Bob", "bob@example.com", "Hello there.")
    app = create_app(db=db, admin_password="secret", demo_mode=True)
    client = TestClient(app)

    cfg = client.get("/config")
    assert cfg.status_code == 200
    assert cfg.json() == {"demoMode": True}

    assert client.get("/admin/messages").status_code == 200
    assert client.get(f"/admin/messages/{msg['id']}").status_code == 200
    patch_res = client.patch(f"/admin/messages/{msg['id']}", json={"status": "Replied"})
    assert patch_res.status_code == 200
    assert patch_res.json()["message"]["status"] == "Replied"
    db.close()


def test_sorting_high_priority_and_review_required_first() -> None:
    db = MessageDatabase(":memory:")
    m1 = db.create_message("LowUser", "a@b.com", "Low priority note.")
    db.update_analysis_success(
        m1["id"],
        {
            "category": "General inquiry",
            "priority": "Low",
            "sentiment": "Neutral",
            "recommendedAction": "Reply later.",
            "details": [],
            "suggestedReply": "Thanks.",
            "reviewRequired": False,
            "reviewReason": "",
        },
    )

    m2 = db.create_message("MedReview", "b@b.com", "Medium review note.")
    db.update_analysis_success(
        m2["id"],
        {
            "category": "Unclear",
            "priority": "Medium",
            "sentiment": "Neutral",
            "recommendedAction": "Clarify.",
            "details": [],
            "suggestedReply": "Could you clarify?",
            "reviewRequired": True,
            "reviewReason": "Unclear request.",
        },
    )

    m3 = db.create_message("HighUser", "c@b.com", "Urgent outage.")
    db.update_analysis_success(
        m3["id"],
        {
            "category": "Urgent escalation",
            "priority": "High",
            "sentiment": "Negative",
            "recommendedAction": "Escalate.",
            "details": [],
            "suggestedReply": "We are investigating.",
            "reviewRequired": True,
            "reviewReason": "Urgent disruption.",
        },
    )

    rows = db.list_messages("all")
    assert [r["name"] for r in rows] == ["HighUser", "MedReview", "LowUser"]
    db.close()


def test_retry_on_failure_marks_review_required() -> None:
    db = MessageDatabase(":memory:")
    attempts = 0

    def failing_llm(_text: str) -> dict:
        nonlocal attempts
        attempts += 1
        raise RuntimeError("Upstream timeout")

    msg = db.create_message("Dana", "dana@example.com", "Need help with order.")
    result = analyze_with_retry(
        msg["id"],
        msg["message"],
        db,
        llm_client=failing_llm,
        max_retries=3,
        retry_delay_seconds=0.0,
    )
    assert attempts == 3
    assert result is not None
    assert result["retryCount"] == 3
    assert result["reviewRequired"] is True
    assert result["status"] == "Analysis failed"
    db.close()


def test_category_normalization_and_invalid_output_rejected() -> None:
    synonym_res = validate_analysis(
        {
            "category": "Quotation Follow-up",
            "priority": "Low",
            "sentiment": "Neutral",
            "recommendedAction": "Acknowledge receipt.",
            "details": [],
            "suggestedReply": "Thank you for confirming.",
            "reviewRequired": False,
            "reviewReason": "",
        }
    )
    assert synonym_res["category"] == "Quotation received"

    fallback_res = validate_analysis(
        {
            "category": "UnrecognizedCategory",
            "priority": "Low",
            "sentiment": "Neutral",
            "recommendedAction": "Review manually.",
            "details": [],
            "suggestedReply": "Could you clarify your request?",
            "reviewRequired": False,
            "reviewReason": "",
        }
    )
    assert fallback_res["category"] == "Unclear"
    assert fallback_res["reviewRequired"] is True

    with pytest.raises(ValueError, match="Invalid priority"):
        analyze_with_llm(
            "Hello",
            llm_client=lambda _t: {"category": "General inquiry", "priority": "InvalidPriority"},
        )


def test_health_and_gmail_deduplication() -> None:
    db = MessageDatabase(":memory:")
    m1 = db.create_message(
        "Sender",
        "sender@example.com",
        "Subject: Quote\n\nPlease send a quote.",
        source="gmail",
        email_message_id="<msg-1@example.com>",
        subject="Quote",
    )
    assert m1["source"] == "gmail"
    assert db.find_by_email_message_id("<msg-1@example.com>") is not None
    assert db.find_by_email_message_id("<missing@example.com>") is None

    app = create_app(db=db, admin_password="secret", demo_mode=False, enable_gmail_poller=False)
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    h = health.json()
    assert h["status"] == "ok"
    assert h["provider"] == "gemini"
    assert "gmail" in h
    assert h["gmail"]["user"] == "artificialintelligenceppt@gmail.com"

    assert client.post("/api/gmail/sync").status_code == 401
    db.close()


def test_send_reply_endpoint_for_gmail_message(monkeypatch: pytest.MonkeyPatch) -> None:
    import main as main_module

    db = MessageDatabase(":memory:")
    msg = db.create_message(
        "Sreejith",
        "jithums2004@gmail.com",
        "Subject: Quotation\n\nPlease send quotation.",
        source="gmail",
        email_message_id="<thread-1@gmail.com>",
        subject="Quotation",
    )

    sent_calls: list[dict] = []

    def fake_send_gmail_reply(to_email: str, subject: str, reply_body: str, in_reply_to: str | None = None) -> None:
        sent_calls.append(
            {
                "to_email": to_email,
                "subject": subject,
                "reply_body": reply_body,
                "in_reply_to": in_reply_to,
            }
        )

    monkeypatch.setattr(main_module, "send_gmail_reply", fake_send_gmail_reply)

    app = create_app(db=db, admin_password="secret", demo_mode=False, enable_gmail_poller=False)
    client = TestClient(app)

    res = client.post(
        f"/api/messages/{msg['id']}/reply",
        headers={"x-admin-password": "secret"},
        json={"editedReply": "Here is our updated quotation."},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["sent_via_email"] is True
    assert body["message"]["status"] == "Replied"
    assert len(sent_calls) == 1
    assert sent_calls[0]["to_email"] == "jithums2004@gmail.com"
    assert sent_calls[0]["in_reply_to"] == "<thread-1@gmail.com>"
    assert client.post(f"/api/messages/{msg['id']}/reply", json={"editedReply": "x"}).status_code == 401
    db.close()


def test_sslmode_and_resend_and_timeout_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    from py_db import _ensure_sslmode_require
    import py_gmail
    import py_llm

    assert "sslmode=require" in _ensure_sslmode_require("postgres://user:pass@db.supabase.co:5432/postgres")
    assert "sslmode=verify-full" in _ensure_sslmode_require("postgresql://user:pass@host:5432/db?sslmode=verify-full")

    assert py_llm._is_retryable_model_error(TimeoutError("timed out")) is True

    posted: list[dict] = []

    class FakeResp:
        status_code = 200
        text = '{"id": "re_123"}'

    def fake_post(url: str, headers: dict, json: dict, timeout: float) -> FakeResp:
        posted.append({"url": url, "headers": headers, "json": json})
        return FakeResp()

    from dataclasses import replace
    monkeypatch.setattr(py_gmail.httpx, "post", fake_post)
    monkeypatch.setattr(py_gmail, "settings", replace(py_gmail.settings, resend_api_key="re_test_key"))
    py_gmail.send_gmail_reply(
        "client@example.com",
        "Quotation",
        body_text="Thanks for reaching out.",
        in_reply_to="<abc@gmail.com>",
    )
    assert len(posted) == 1
    assert posted[0]["url"] == "https://api.resend.com/emails"
    assert posted[0]["json"]["to"] == ["client@example.com"]
    assert posted[0]["json"]["headers"]["In-Reply-To"] == "<abc@gmail.com>"


def test_auth_bypassed_when_admin_password_unset() -> None:
    db = MessageDatabase(":memory:")
    msg = db.create_message("Bob", "bob@example.com", "Hello there.")
    app = create_app(db=db, admin_password="", demo_mode=False, enable_gmail_poller=False)
    client = TestClient(app)

    auth_status = client.get("/admin/auth-status")
    assert auth_status.status_code == 200
    assert auth_status.json() == {"authRequired": False, "authenticated": True}

    assert client.get("/admin/messages").status_code == 200
    assert client.get(f"/admin/messages/{msg['id']}").status_code == 200
    reply_res = client.post(f"/api/messages/{msg['id']}/reply", json={"editedReply": "Thanks Bob!"})
    assert reply_res.status_code == 200
    assert reply_res.json()["message"]["status"] == "Replied"
    # /api/gmail/sync should bypass 401 auth (may return 400 if GMAIL_APP_PASSWORD is unset, or 200 if set)
    assert client.post("/api/gmail/sync").status_code != 401
    db.close()