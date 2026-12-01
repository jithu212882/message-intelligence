from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any, Callable, Optional

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from py_config import BASE_DIR, settings
from py_db import MessageDatabase
from py_llm import analyze_message_sync, analyze_with_llm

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
) -> FastAPI:
    app = FastAPI(title="Message Intelligence", version="1.1.0")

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

    database = db or MessageDatabase(settings.db_path)
    pwd = admin_password if admin_password is not None else settings.admin_password
    is_demo = demo_mode if demo_mode is not None else settings.demo_mode
    max_len = max_message_length if max_message_length is not None else settings.max_message_length
    session_secret = hashlib.sha256(f"{pwd}:session".encode("utf-8")).hexdigest()

    def make_session_token() -> str:
        return hmac.new(
            session_secret.encode("utf-8"),
            b"admin-authenticated",
            hashlib.sha256,
        ).hexdigest()

    def is_authenticated(request: Request) -> bool:
        if is_demo:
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

    @app.get("/config")
    def get_config() -> dict[str, bool]:
        return {"demoMode": is_demo}

    @app.post("/messages", status_code=status.HTTP_201_CREATED)
    async def create_message(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid request body.")

        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body is required.")

        name = body.get("name")
        email = body.get("email")
        message = body.get("message")

        if not isinstance(name, str) or not name.strip():
            raise HTTPException(status_code=400, detail="Name is required.")
        if len(name.strip()) > 120:
            raise HTTPException(status_code=400, detail="Name must be 120 characters or fewer.")
        if not isinstance(email, str) or not EMAIL_REGEX.match(email.strip()) or len(email.strip()) > 200:
            raise HTTPException(status_code=400, detail="A valid email address is required.")
        if not isinstance(message, str) or not message.strip():
            raise HTTPException(status_code=400, detail="Message is required.")
        if len(message.strip()) > max_len:
            raise HTTPException(status_code=400, detail=f"Message must be {max_len} characters or fewer.")

        created = database.create_message(name, email, message)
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

    @app.post("/admin/login")
    def admin_login(payload: LoginRequest, response: Response) -> dict[str, bool]:
        if payload.password != pwd:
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

        updated = database.update_message_admin(
            msg_id,
            status=new_status,
            edited_reply=edited_reply,
            action_completed=action_completed,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Message not found.")
        return {"message": updated}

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
