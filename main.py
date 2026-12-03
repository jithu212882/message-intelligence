from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
from contextlib import asynccontextmanager
from typing import Any, Callable, Optional

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from py_config import BASE_DIR, settings
from py_db import MessageDatabase
from py_gmail import send_gmail_reply, sync_gmail_inbox
from py_llm import analyze_message_sync, analyze_with_llm

logger = logging.getLogger("message_intelligence")
EMAIL_REGEX = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class LoginRequest(BaseModel):
    password: str = ""


class AnalyzeRequest(BaseModel):
    message: str = ""


def create_app(
    db: Optional[MessageDatabase] = None,
    admin_password: Optional[str] = None,
    demo_mode: Optional[bool] = None,
    max_message_length: Optional[int] = None,
    llm_client: Optional[Callable[[str], dict[str, Any]]] = None,
    enable_gmail_poller: bool = True,
) -> FastAPI:
    database = db or MessageDatabase(settings.db_path, database_url=settings.database_url)
    pwd = (admin_password if admin_password is not None else settings.admin_password).strip()
    auth_enabled = bool(pwd)
    is_demo = demo_mode if demo_mode is not None else settings.demo_mode
    max_len = max_message_length if max_message_length is not None else settings.max_message_length
    session_secret = hashlib.sha256(f"{pwd}:session".encode("utf-8")).hexdigest()

    gmail_state: dict[str, Any] = {
        "user": settings.gmail_user,
        "configured": settings.gmail_configured,
        "autoSync": settings.gmail_auto_sync,
        "pollSeconds": settings.gmail_poll_seconds,
        "lastSyncStatus": "ready" if settings.gmail_configured else "awaiting_app_password",
        "lastError": "",
    }

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stop_event = asyncio.Event()
        poller_task = None

        async def _poll_loop() -> None:
            while not stop_event.is_set():
                try:
                    res = await asyncio.to_thread(sync_gmail_inbox, database, llm_client, 5)
                    gmail_state["lastSyncStatus"] = res.get("status", "ok")
                    gmail_state["lastError"] = ""
                except Exception as exc:
                    logger.warning("Gmail background sync error: %s", exc)
                    gmail_state["lastSyncStatus"] = "error"
                    gmail_state["lastError"] = str(exc)[:200]
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=settings.gmail_poll_seconds)
                except asyncio.TimeoutError:
                    pass

        if enable_gmail_poller and settings.gmail_auto_sync and settings.gmail_configured:
            poller_task = asyncio.create_task(_poll_loop())
        elif not settings.gmail_configured:
            logger.info("Gmail auto-sync paused: GMAIL_APP_PASSWORD is not configured yet.")

        try:
            yield
        finally:
            stop_event.set()
            if poller_task is not None:
                poller_task.cancel()
                try:
                    await poller_task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(title="Message Intelligence", version="1.2.0", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def make_session_token() -> str:
        return hmac.new(
            session_secret.encode("utf-8"),
            b"admin-authenticated",
            hashlib.sha256,
        ).hexdigest()

    def is_authenticated(request: Request) -> bool:
        if is_demo or not auth_enabled:
            return True
        expected = make_session_token()
        cookie_token = request.cookies.get("mi_session")
        if cookie_token and hmac.compare_digest(cookie_token, expected):
            return True

        auth_header = request.headers.get("authorization", "")
        if auth_header.startswith("Bearer "):
            bearer = auth_header[7:].strip()
            if bearer in (pwd, expected):
                return True

        if request.headers.get("x-admin-password") == pwd:
            return True

        return False

    def require_auth(request: Request) -> None:
        if not is_authenticated(request):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
            )

    @app.get("/health")
    def get_health() -> dict[str, Any]:
        return {
            "status": "ok",
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "gmail": gmail_state,
        }

    @app.get("/config")
    def get_config() -> dict[str, bool]:
        return {"demoMode": is_demo}

    @app.post("/api/gmail/sync")
    def manual_gmail_sync(request: Request, max_emails: int = 15) -> dict[str, Any]:
        require_auth(request)
        if not settings.gmail_configured:
            raise HTTPException(
                status_code=400,
                detail="GMAIL_APP_PASSWORD is not configured in .env yet.",
            )
        limit = max(1, min(max_emails, 50))
        try:
            res = sync_gmail_inbox(database, llm_client=llm_client, max_emails=limit)
            gmail_state["lastSyncStatus"] = res.get("status", "ok")
            gmail_state["lastError"] = ""
            return res
        except Exception as exc:
            gmail_state["lastSyncStatus"] = "error"
            gmail_state["lastError"] = str(exc)[:200]
            raise HTTPException(status_code=502, detail=f"Gmail sync failed: {exc}")

    def _ingest_and_analyze(
        name: str,
        email_addr: str,
        message: str,
        source: str = "web",
        thread_id: Optional[str] = None,
        subject: Optional[str] = None,
    ) -> dict[str, Any]:
        created = database.create_message(
            name,
            email_addr,
            message,
            source=source,
            thread_id=thread_id,
            subject=subject,
        )
        analyzed = analyze_message_sync(
            created["id"],
            created["message"],
            database,
            llm_client=llm_client,
            received_at=created["createdAt"],
        )
        final_record = analyzed or created
        return {
            "id": final_record["id"],
            "status": final_record["status"],
            "createdAt": final_record["createdAt"],
        }

    @app.post("/messages", status_code=status.HTTP_201_CREATED)
    async def create_message(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid request body.")

        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body is required.")

        name = body.get("name")
        email_addr = body.get("email")
        message = body.get("message")
        source = body.get("source") if isinstance(body.get("source"), str) and body.get("source").strip() else "web"
        thread_id = body.get("threadId") if isinstance(body.get("threadId"), str) else None

        if not isinstance(name, str) or not name.strip():
            raise HTTPException(status_code=400, detail="Name is required.")
        if len(name.strip()) > 120:
            raise HTTPException(status_code=400, detail="Name must be 120 characters or fewer.")
        if not isinstance(email_addr, str) or not EMAIL_REGEX.match(email_addr.strip()) or len(email_addr.strip()) > 200:
            raise HTTPException(status_code=400, detail="A valid email address is required.")
        if not isinstance(message, str) or not message.strip():
            raise HTTPException(status_code=400, detail="Message is required.")
        if len(message.strip()) > max_len:
            raise HTTPException(status_code=400, detail=f"Message must be {max_len} characters or fewer.")

        return _ingest_and_analyze(name, email_addr, message, source=source.strip(), thread_id=thread_id)

    @app.get("/api/webhooks/whatsapp")
    def verify_whatsapp_webhook(request: Request) -> Response:
        mode = request.query_params.get("hub.mode")
        token = request.query_params.get("hub.verify_token")
        challenge = request.query_params.get("hub.challenge", "")
        if mode == "subscribe" and settings.whatsapp_verify_token and token == settings.whatsapp_verify_token:
            return Response(content=challenge, media_type="text/plain")
        raise HTTPException(status_code=403, detail="Invalid WhatsApp webhook verification token.")

    @app.post("/api/webhooks/whatsapp", status_code=status.HTTP_201_CREATED)
    async def ingest_whatsapp_webhook(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid JSON payload.")
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="JSON object required.")
        sender_name = str(body.get("name") or body.get("from") or "WhatsApp User").strip()[:120]
        sender_contact = str(body.get("email") or body.get("from") or "whatsapp@unknown.local").strip()[:200]
        text = str(body.get("message") or body.get("text") or "").strip()
        thread_id = str(body.get("threadId") or body.get("from") or "").strip() or None
        if not text:
            raise HTTPException(status_code=400, detail="Message text is required.")
        return _ingest_and_analyze(
            sender_name,
            sender_contact,
            text[:max_len],
            source="whatsapp",
            thread_id=thread_id,
        )

    @app.post("/analyze")
    def analyze_direct(payload: AnalyzeRequest) -> dict[str, Any]:
        text = payload.message.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Message is required.")
        if len(text) > max_len:
            raise HTTPException(status_code=400, detail=f"Message must be {max_len} characters or fewer.")
        try:
            return analyze_with_llm(text, llm_client=llm_client)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc) or "Unable to analyze message.")

    @app.get("/admin/auth-status")
    def admin_auth_status(request: Request) -> dict[str, bool]:
        return {
            "authRequired": auth_enabled and not is_demo,
            "authenticated": is_authenticated(request),
        }

    @app.post("/admin/login")
    def admin_login(payload: LoginRequest, response: Response) -> dict[str, bool]:
        if auth_enabled and payload.password != pwd:
            raise HTTPException(status_code=401, detail="Invalid password.")
        token = make_session_token()
        response.set_cookie(
            key="mi_session",
            value=token,
            httponly=True,
            path="/",
            samesite="lax",
        )
        return {"ok": True}

    @app.post("/admin/logout")
    def admin_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(key="mi_session", path="/")
        return {"ok": True}

    @app.get("/admin/messages")
    def list_admin_messages(request: Request, filter: str = "all") -> dict[str, Any]:
        require_auth(request)
        return {
            "messages": database.list_messages(filter),
            "counts": database.get_counts(),
        }

    @app.get("/admin/messages/{msg_id}")
    def get_admin_message(msg_id: int, request: Request) -> dict[str, Any]:
        require_auth(request)
        found = database.get_message_by_id(msg_id)
        if found is None:
            raise HTTPException(status_code=404, detail="Message not found.")
        return {"message": found}

    @app.post("/admin/messages/{msg_id}/retry")
    def retry_admin_message(msg_id: int, request: Request) -> dict[str, Any]:
        require_auth(request)
        found = database.get_message_by_id(msg_id)
        if found is None:
            raise HTTPException(status_code=404, detail="Message not found.")
        updated = analyze_message_sync(
            found["id"],
            found["message"],
            database,
            llm_client=llm_client,
            received_at=found["createdAt"],
        )
        return {"message": updated}

    @app.patch("/admin/messages/{msg_id}")
    async def patch_admin_message(msg_id: int, request: Request) -> dict[str, Any]:
        require_auth(request)
        existing = database.get_message_by_id(msg_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Message not found.")

        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid request body.")

        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Invalid request body.")

        new_status = body.get("status")
        edited_reply = body.get("editedReply")
        action_completed = body.get("actionCompleted")

        if new_status is not None and new_status not in ("New", "Replied"):
            raise HTTPException(status_code=400, detail="Invalid status value.")
        if edited_reply is not None and not isinstance(edited_reply, str):
            raise HTTPException(status_code=400, detail="editedReply must be a string.")
        if action_completed is not None and not isinstance(action_completed, bool):
            raise HTTPException(status_code=400, detail="actionCompleted must be a boolean.")

        if new_status == "Replied" and existing.get("source") == "gmail":
            reply_text = edited_reply if edited_reply is not None else existing.get("suggestedReply", "")
            if not reply_text.strip():
                raise HTTPException(status_code=400, detail="Reply text cannot be empty.")
            try:
                send_gmail_reply(
                    to_email=existing["email"],
                    subject=existing.get("subject", ""),
                    reply_body=reply_text,
                    in_reply_to=existing.get("emailMessageId") or None,
                )
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"Failed to send Gmail reply: {exc}")

        updated = database.update_message_admin(
            msg_id,
            status=new_status,
            edited_reply=edited_reply,
            action_completed=action_completed,
        )
        return {"message": updated}

    @app.post("/api/messages/{msg_id}/reply")
    @app.post("/api/messages/{msg_id}/send-reply")
    async def send_reply_endpoint(msg_id: int, request: Request) -> dict[str, Any]:
        require_auth(request)
        existing = database.get_message_by_id(msg_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Message not found.")

        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}

        edited_reply = body.get("editedReply")
        if edited_reply is None:
            edited_reply = body.get("reply")
        reply_text = edited_reply if isinstance(edited_reply, str) else existing.get("suggestedReply", "")
        if not reply_text.strip():
            raise HTTPException(status_code=400, detail="Reply text cannot be empty.")

        sent_via_email = False
        should_email = existing.get("source") == "gmail" or body.get("sendEmail") is True
        can_email = settings.gmail_oauth_configured or settings.resend_configured or settings.gmail_configured
        if should_email and can_email and EMAIL_REGEX.match(existing.get("email", "")):
            try:
                send_gmail_reply(
                    to_email=existing["email"],
                    subject=existing.get("subject", ""),
                    reply_body=reply_text,
                    in_reply_to=existing.get("emailMessageId") or None,
                )
                sent_via_email = True
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"Failed to send email reply: {exc}")

        updated = database.update_message_admin(
            msg_id,
            status="Replied",
            edited_reply=reply_text,
        )
        return {
            "ok": True,
            "sent_via_email": sent_via_email,
            "message": updated,
        }

    no_cache = {"Cache-Control": "no-store, no-cache, must-revalidate"}

    @app.get("/")
    def serve_index() -> FileResponse:
        return FileResponse(BASE_DIR / "index.html", media_type="text/html", headers=no_cache)

    @app.get("/admin")
    def serve_admin() -> FileResponse:
        return FileResponse(BASE_DIR / "admin.html", media_type="text/html", headers=no_cache)

    @app.get("/styles.css")
    def serve_css() -> FileResponse:
        return FileResponse(BASE_DIR / "styles.css", media_type="text/css", headers=no_cache)

    @app.get("/app.js")
    def serve_app_js() -> FileResponse:
        return FileResponse(BASE_DIR / "app.js", media_type="application/javascript", headers=no_cache)

    @app.get("/admin.js")
    def serve_admin_js() -> FileResponse:
        return FileResponse(BASE_DIR / "admin.js", media_type="application/javascript", headers=no_cache)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=settings.port, reload=False)