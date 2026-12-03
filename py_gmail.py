from __future__ import annotations

import base64
import email
import imaplib
import logging
import re
import smtplib
from email.header import decode_header
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any, Callable, Optional

import httpx

from py_config import settings
from py_db import MessageDatabase
from py_llm import analyze_message_sync

logger = logging.getLogger("message_intelligence.gmail")


def _decode_mime_header(value: Optional[str]) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    decoded: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            decoded.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(chunk)
    return "".join(decoded).strip()


def _extract_plain_text(msg: email.message.Message) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition") or "")
            if content_type == "text/plain" and "attachment" not in disposition.lower():
                payload = part.get_payload(decode=True)
                if payload is not None:
                    charset = part.get_content_charset() or "utf-8"
                    return payload.decode(charset, errors="replace").strip()
        return ""
    payload = msg.get_payload(decode=True)
    if payload is None:
        return str(msg.get_payload() or "").strip()
    charset = msg.get_content_charset() or "utf-8"
    return payload.decode(charset, errors="replace").strip()


def sync_gmail_inbox(
    db: MessageDatabase,
    llm_client: Optional[Callable[[str], dict[str, Any]]] = None,
    max_emails: int = 15,
) -> dict[str, Any]:
    if not settings.gmail_configured:
        return {
            "synced": 0,
            "skipped": 0,
            "status": "not_configured",
            "detail": "GMAIL_APP_PASSWORD is not configured.",
        }

    imported = 0
    skipped = 0
    mail = imaplib.IMAP4_SSL("imap.gmail.com", 993)
    try:
        mail.login(settings.gmail_user, settings.gmail_app_password)
        mail.select("INBOX")
        typ, data = mail.search(None, "ALL")
        if typ != "OK" or not data or not data[0]:
            return {"synced": 0, "skipped": 0, "status": "ok"}

        ids = data[0].split()[-max_emails:]
        for uid in ids:
            res_type, msg_data = mail.fetch(uid, "(RFC822)")
            if res_type != "OK" or not msg_data:
                continue
            raw_bytes = None
            for part in msg_data:
                if isinstance(part, tuple):
                    raw_bytes = part[1]
                    break
            if not raw_bytes:
                continue

            parsed = email.message_from_bytes(raw_bytes)
            msg_id_header = (parsed.get("Message-ID") or "").strip()
            if msg_id_header and db.find_by_email_message_id(msg_id_header):
                skipped += 1
                continue

            sender_raw = _decode_mime_header(parsed.get("From"))
            sender_name, sender_email = parseaddr(sender_raw)
            if not sender_email:
                continue
            display_name = sender_name or sender_email.split("@")[0]

            subject = _decode_mime_header(parsed.get("Subject")) or "(No subject)"
            body_text = _extract_plain_text(parsed)
            if not body_text:
                body_text = subject

            created_at = None
            date_hdr = parsed.get("Date")
            if date_hdr:
                try:
                    dt = parsedate_to_datetime(date_hdr)
                    created_at = dt.astimezone().isoformat()
                except Exception:
                    created_at = None

            if not msg_id_header and db.find_by_email_fingerprint(sender_email, subject, created_at):
                skipped += 1
                continue

            refs_hdr = (parsed.get("References") or "").strip()
            in_reply_hdr = (parsed.get("In-Reply-To") or "").strip()
            norm_subj = re.sub(r"^(re|fwd?):\s*", "", subject, flags=re.IGNORECASE).strip().lower()
            thread_id = (refs_hdr.split()[0] if refs_hdr else "") or in_reply_hdr or msg_id_header or f"subj:{norm_subj}"

            full_message = f"Subject: {subject}\n\n{body_text}" if subject != "(No subject)" else body_text
            created = db.create_message(
                name=display_name[:120],
                email=sender_email[:200],
                message=full_message[: settings.max_message_length],
                source="gmail",
                email_message_id=msg_id_header or None,
                subject=subject[:300],
                created_at=created_at,
                thread_id=thread_id[:300],
                received_at=created_at,
            )
            analyze_message_sync(
                created["id"],
                created["message"],
                db,
                llm_client=llm_client,
                received_at=created["createdAt"],
            )
            imported += 1
        return {"synced": imported, "skipped": skipped, "status": "ok"}
    finally:
        try:
            mail.logout()
        except Exception:
            pass


def send_gmail_reply(
    to_email: str,
    subject: str,
    reply_body: Optional[str] = None,
    in_reply_to: Optional[str] = None,
    body_text: Optional[str] = None,
) -> None:
    text = reply_body if reply_body is not None else (body_text or "")
    clean_subject = (subject or "").strip()
    if clean_subject and not clean_subject.lower().startswith("re:"):
        formatted_subject = f"Re: {clean_subject}"
    else:
        formatted_subject = clean_subject or "Re: Your message"

    if settings.gmail_oauth_configured:
        token_resp = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": settings.gmail_client_id,
                "client_secret": settings.gmail_client_secret,
                "refresh_token": settings.gmail_refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=20.0,
        )
        if token_resp.status_code >= 400:
            raise RuntimeError(f"Gmail OAuth token error ({token_resp.status_code}): {token_resp.text[:200]}")
        access_token = token_resp.json().get("access_token", "")
        if not access_token:
            raise RuntimeError("Gmail OAuth token response did not include access_token.")

        msg = EmailMessage()
        msg["From"] = settings.gmail_user
        msg["To"] = to_email
        msg["Subject"] = formatted_subject
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = in_reply_to
        msg.set_content(text)

        raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        send_resp = httpx.post(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json={"raw": raw_b64},
            timeout=20.0,
        )
        if send_resp.status_code >= 400:
            raise RuntimeError(f"Gmail REST API send error ({send_resp.status_code}): {send_resp.text[:200]}")
        logger.info("Reply sent via Gmail REST API (HTTPS) to %s", to_email)
        return

    if settings.resend_configured:
        from_addr = settings.resend_from_email or "Message Intelligence <onboarding@resend.dev>"
        payload: dict[str, Any] = {
            "from": from_addr,
            "to": [to_email],
            "subject": formatted_subject,
            "text": text,
        }
        if settings.gmail_user:
            payload["reply_to"] = settings.gmail_user
        if in_reply_to:
            payload["headers"] = {
                "In-Reply-To": in_reply_to,
                "References": in_reply_to,
            }
        resp = httpx.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {settings.resend_api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=20.0,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Resend API error ({resp.status_code}): {resp.text[:200]}")
        logger.info("Reply sent via Resend HTTPS API to %s", to_email)
        return

    if not settings.gmail_configured:
        raise RuntimeError("Neither RESEND_API_KEY nor GMAIL_APP_PASSWORD is configured.")

    msg = EmailMessage()
    msg["From"] = settings.gmail_user
    msg["To"] = to_email
    msg["Subject"] = formatted_subject

    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to

    msg.set_content(text)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as smtp:
        smtp.login(settings.gmail_user, settings.gmail_app_password)
        smtp.send_message(msg)
    logger.info("Reply sent via Gmail SMTP to %s", to_email)