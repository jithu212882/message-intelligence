from __future__ import annotations

import json
import logging
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

logger = logging.getLogger("message_intelligence.db")


def _ensure_sslmode_require(database_url: str) -> str:
    url = database_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    parts = urlsplit(url)
    query_params = dict(parse_qsl(parts.query, keep_blank_values=True))
    if "sslmode" not in query_params:
        query_params["sslmode"] = "require"
    new_query = urlencode(query_params)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))


class MessageDatabase:
    def __init__(self, db_path: str = "", database_url: str = "") -> None:
        self._lock = threading.Lock()
        cleaned_url = (database_url or "").strip()
        if not cleaned_url and db_path.startswith(("postgres://", "postgresql://")):
            cleaned_url = db_path.strip()

        self._is_postgres = bool(cleaned_url)
        self._pg_url = _ensure_sslmode_require(cleaned_url) if self._is_postgres else ""

        if self._is_postgres:
            self._conn = self._connect_postgres()
        else:
            target_path = db_path or ":memory:"
            if target_path != ":memory:":
                Path(target_path).parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(target_path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row

        self._init_schema()

    def _connect_postgres(self) -> Any:
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self._pg_url, row_factory=dict_row, autocommit=False)

    def _q(self, sql: str) -> str:
        return sql.replace("?", "%s") if self._is_postgres else sql

    def _execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        query = self._q(sql)
        if self._is_postgres:
            try:
                cur = self._conn.cursor()
                cur.execute(query, params)
                return cur
            except Exception:
                try:
                    self._conn.rollback()
                except Exception:
                    pass
                if getattr(self._conn, "closed", False):
                    self._conn = self._connect_postgres()
                    cur = self._conn.cursor()
                    cur.execute(query, params)
                    return cur
                raise
        return self._conn.execute(query, params)

    def _init_schema(self) -> None:
        with self._lock:
            if self._is_postgres:
                try:
                    self._execute("SET lock_timeout = '5s'")
                    self._execute("SET statement_timeout = '60s'")
                except Exception:
                    try:
                        self._conn.rollback()
                    except Exception:
                        pass

                try:
                    self._execute(
                        """
                        CREATE TABLE IF NOT EXISTS messages (
                            id SERIAL PRIMARY KEY,
                            name TEXT NOT NULL,
                            email TEXT NOT NULL,
                            message TEXT NOT NULL,
                            created_at TEXT NOT NULL,
                            status TEXT NOT NULL DEFAULT 'Analysis pending',
                            category TEXT,
                            priority TEXT,
                            sentiment TEXT,
                            recommended_action TEXT,
                            details_json TEXT,
                            extracted_entities_json TEXT,
                            missing_information_json TEXT,
                            suggested_reply TEXT,
                            suggested_replies_json TEXT,
                            edited_reply TEXT,
                            review_required INTEGER NOT NULL DEFAULT 0,
                            review_reason TEXT,
                            error_message TEXT,
                            action_completed INTEGER NOT NULL DEFAULT 0,
                            replied_at TEXT,
                            retry_count INTEGER NOT NULL DEFAULT 0,
                            source TEXT NOT NULL DEFAULT 'web',
                            email_message_id TEXT,
                            subject TEXT,
                            thread_id TEXT,
                            received_at TEXT,
                            sla_due_at TEXT,
                            reply_mode TEXT
                        )
                        """
                    )
                    self._conn.commit()
                except Exception as exc:
                    logger.warning("Skipping CREATE TABLE IF NOT EXISTS messages due to error: %s", exc)
                    try:
                        self._conn.rollback()
                    except Exception:
                        pass

                existing_cols: set[str] = set()
                try:
                    col_rows = self._execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'messages'"
                    ).fetchall()
                    existing_cols = {r["column_name"] for r in col_rows}
                except Exception:
                    try:
                        self._conn.rollback()
                    except Exception:
                        pass

                migrations = {
                    "extracted_entities_json": "TEXT",
                    "missing_information_json": "TEXT",
                    "suggested_replies_json": "TEXT",
                    "error_message": "TEXT",
                    "action_completed": "INTEGER NOT NULL DEFAULT 0",
                    "replied_at": "TEXT",
                    "source": "TEXT NOT NULL DEFAULT 'web'",
                    "email_message_id": "TEXT",
                    "subject": "TEXT",
                    "thread_id": "TEXT",
                    "received_at": "TEXT",
                    "sla_due_at": "TEXT",
                    "reply_mode": "TEXT",
                }
                for col_name, col_type in migrations.items():
                    if existing_cols and col_name in existing_cols:
                        continue
                    try:
                        self._execute(f"ALTER TABLE messages ADD COLUMN IF NOT EXISTS {col_name} {col_type}")
                        self._conn.commit()
                    except Exception:
                        try:
                            self._conn.rollback()
                        except Exception:
                            pass

                try:
                    self._execute(
                        "CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_email_message_id "
                        "ON messages (email_message_id) WHERE email_message_id IS NOT NULL"
                    )
                    self._conn.commit()
                except Exception:
                    try:
                        self._conn.rollback()
                    except Exception:
                        pass

                try:
                    self._execute("SET lock_timeout = DEFAULT")
                    self._execute("SET statement_timeout = DEFAULT")
                    self._conn.commit()
                except Exception:
                    try:
                        self._conn.rollback()
                    except Exception:
                        pass
            else:
                self._conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        email TEXT NOT NULL,
                        message TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'Analysis pending',
                        category TEXT,
                        priority TEXT,
                        sentiment TEXT,
                        recommended_action TEXT,
                        details_json TEXT,
                        extracted_entities_json TEXT,
                        missing_information_json TEXT,
                        suggested_reply TEXT,
                        edited_reply TEXT,
                        review_required INTEGER NOT NULL DEFAULT 0,
                        review_reason TEXT,
                        error_message TEXT,
                        action_completed INTEGER NOT NULL DEFAULT 0,
                        replied_at TEXT,
                        retry_count INTEGER NOT NULL DEFAULT 0
                    )
                    """
                )
                existing_cols = {
                    row["name"]
                    for row in self._conn.execute("PRAGMA table_info(messages)").fetchall()
                }
                migrations = {
                    "extracted_entities_json": "TEXT",
                    "missing_information_json": "TEXT",
                    "suggested_replies_json": "TEXT",
                    "error_message": "TEXT",
                    "action_completed": "INTEGER NOT NULL DEFAULT 0",
                    "replied_at": "TEXT",
                    "source": "TEXT NOT NULL DEFAULT 'web'",
                    "email_message_id": "TEXT",
                    "subject": "TEXT",
                    "thread_id": "TEXT",
                    "received_at": "TEXT",
                    "sla_due_at": "TEXT",
                    "reply_mode": "TEXT",
                }
                for col_name, col_type in migrations.items():
                    if col_name not in existing_cols:
                        self._conn.execute(f"ALTER TABLE messages ADD COLUMN {col_name} {col_type}")
                self._conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_email_message_id "
                    "ON messages (email_message_id) WHERE email_message_id IS NOT NULL"
                )
                self._conn.commit()

    @staticmethod
    def _format_row(row: Optional[Any]) -> Optional[dict[str, Any]]:
        if row is None:
            return None
        row_keys = set(row.keys())
        details: list[dict[str, str]] = []
        if row["details_json"]:
            try:
                details = json.loads(row["details_json"])
            except Exception:
                details = []

        extracted_entities: dict[str, Any] = {"names": [], "dates": [], "requestedActions": []}
        if row["extracted_entities_json"]:
            try:
                extracted_entities = json.loads(row["extracted_entities_json"])
            except Exception:
                pass

        missing_information: list[str] = []
        if row["missing_information_json"]:
            try:
                missing_information = json.loads(row["missing_information_json"])
            except Exception:
                pass

        suggested = row["edited_reply"] if row["edited_reply"] is not None else (row["suggested_reply"] or "")
        suggested_replies: list[str] = []
        if "suggested_replies_json" in row_keys and row["suggested_replies_json"]:
            try:
                suggested_replies = json.loads(row["suggested_replies_json"])
            except Exception:
                suggested_replies = []
        if not suggested_replies and row["suggested_reply"]:
            suggested_replies = [row["suggested_reply"]]

        return {
            "id": row["id"],
            "name": row["name"],
            "email": row["email"],
            "message": row["message"],
            "createdAt": row["created_at"],
            "status": row["status"],
            "category": row["category"] or "",
            "priority": row["priority"] or "Medium",
            "sentiment": row["sentiment"] or "Neutral",
            "recommendedAction": row["recommended_action"] or "",
            "details": details,
            "extractedEntities": extracted_entities,
            "missingInformation": missing_information,
            "suggestedReply": suggested,
            "suggestedReplies": suggested_replies,
            "reviewRequired": bool(row["review_required"]),
            "reviewReason": row["review_reason"] or "",
            "errorMessage": row["error_message"] or "",
            "actionCompleted": bool(row["action_completed"]),
            "repliedAt": row["replied_at"] or "",
            "retryCount": row["retry_count"],
            "source": row["source"] if "source" in row_keys and row["source"] else "web",
            "emailMessageId": row["email_message_id"] if "email_message_id" in row_keys and row["email_message_id"] else "",
            "subject": row["subject"] if "subject" in row_keys and row["subject"] else "",
            "threadId": row["thread_id"] if "thread_id" in row_keys and row["thread_id"] else "",
            "receivedAt": row["received_at"] if "received_at" in row_keys and row["received_at"] else row["created_at"],
            "slaDueAt": row["sla_due_at"] if "sla_due_at" in row_keys and row["sla_due_at"] else "",
            "slaBreached": MessageDatabase._is_sla_breached(
                row["status"],
                row["sla_due_at"] if "sla_due_at" in row_keys and row["sla_due_at"] else "",
            ),
            "replyMode": row["reply_mode"] if "reply_mode" in row_keys and row["reply_mode"] else "",
        }

    @staticmethod
    def _compute_sla_due_at(priority: str, received_at: str) -> str:
        hours_map = {"High": 2, "Medium": 12, "Low": 24}
        hours = hours_map.get(priority, 12)
        try:
            base = datetime.fromisoformat(received_at.replace("Z", "+00:00"))
        except Exception:
            base = datetime.now(timezone.utc)
        due = base.astimezone(timezone.utc) + timedelta(hours=hours)
        return due.replace(microsecond=0).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _is_sla_breached(status: str, sla_due_at: str) -> bool:
        if status == "Replied" or not sla_due_at:
            return False
        try:
            due = datetime.fromisoformat(sla_due_at.replace("Z", "+00:00"))
            return datetime.now(timezone.utc) > due.astimezone(timezone.utc)
        except Exception:
            return False

    def create_message(
        self,
        name: str,
        email: str,
        message: str,
        source: str = "web",
        email_message_id: Optional[str] = None,
        subject: Optional[str] = None,
        created_at: Optional[str] = None,
        thread_id: Optional[str] = None,
        received_at: Optional[str] = None,
    ) -> dict[str, Any]:
        ts = created_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        rec_ts = received_at or ts
        values = (
            name.strip(),
            email.strip(),
            message.strip(),
            ts,
            "Analysis pending",
            source,
            email_message_id,
            subject,
            thread_id,
            rec_ts,
        )
        with self._lock:
            if self._is_postgres:
                cur = self._execute(
                    """
                    INSERT INTO messages (name, email, message, created_at, status, source, email_message_id, subject, thread_id, received_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    RETURNING id
                    """,
                    values,
                )
                row = cur.fetchone()
                self._conn.commit()
                msg_id = int(row["id"])
            else:
                cur = self._execute(
                    """
                    INSERT INTO messages (name, email, message, created_at, status, source, email_message_id, subject, thread_id, received_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    values,
                )
                self._conn.commit()
                msg_id = int(cur.lastrowid)
        result = self.get_message_by_id(msg_id)
        assert result is not None
        return result

    def get_thread_history(
        self,
        thread_id: str,
        exclude_msg_id: Optional[int] = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        if not thread_id:
            return []
        with self._lock:
            if exclude_msg_id is not None:
                rows = self._execute(
                    "SELECT * FROM messages WHERE thread_id = ? AND id != ? ORDER BY id ASC LIMIT ?",
                    (thread_id, exclude_msg_id, limit),
                ).fetchall()
            else:
                rows = self._execute(
                    "SELECT * FROM messages WHERE thread_id = ? ORDER BY id ASC LIMIT ?",
                    (thread_id, limit),
                ).fetchall()
        return [self._format_row(r) for r in rows if r is not None]

    def get_recent_approved_examples(
        self,
        category: Optional[str] = None,
        limit: int = 3,
    ) -> list[dict[str, str]]:
        with self._lock:
            if category:
                rows = self._execute(
                    "SELECT category, message, suggested_reply, edited_reply, reply_mode FROM messages "
                    "WHERE status = 'Replied' AND category = ? ORDER BY id DESC LIMIT ?",
                    (category, limit),
                ).fetchall()
            else:
                rows = self._execute(
                    "SELECT category, message, suggested_reply, edited_reply, reply_mode FROM messages "
                    "WHERE status = 'Replied' ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        examples: list[dict[str, str]] = []
        for r in rows:
            final_reply = r["edited_reply"] if r["edited_reply"] is not None else (r["suggested_reply"] or "")
            if final_reply.strip():
                examples.append(
                    {
                        "category": r["category"] or "",
                        "message": (r["message"] or "")[:300],
                        "approvedReply": final_reply[:400],
                        "replyMode": r["reply_mode"] or "as_is",
                    }
                )
        return examples

    def find_by_email_message_id(self, email_message_id: str) -> Optional[dict[str, Any]]:
        if not email_message_id:
            return None
        with self._lock:
            row = self._execute(
                "SELECT * FROM messages WHERE email_message_id = ?",
                (email_message_id,),
            ).fetchone()
        return self._format_row(row)

    def find_by_email_fingerprint(self, sender_email: str, subject: str, created_at: Optional[str]) -> Optional[dict[str, Any]]:
        if not sender_email or not created_at:
            return None
        with self._lock:
            row = self._execute(
                "SELECT * FROM messages WHERE source = 'gmail' AND email = ? AND subject = ? AND created_at = ?",
                (sender_email.strip(), (subject or "").strip(), created_at),
            ).fetchone()
        return self._format_row(row)

    def get_message_by_id(self, msg_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
        return self._format_row(row)

    def get_counts(self) -> dict[str, int]:
        with self._lock:
            rows = self._execute("SELECT status, review_required FROM messages").fetchall()
        counts = {"all": len(rows), "new": 0, "review_required": 0, "replied": 0}
        for r in rows:
            if r["status"] == "New":
                counts["new"] += 1
            if r["review_required"] and r["status"] != "Replied":
                counts["review_required"] += 1
            if r["status"] == "Replied":
                counts["replied"] += 1
        return counts

    def list_messages(self, filter_name: str = "all") -> list[dict[str, Any]]:
        where_clause = ""
        params: list[Any] = []

        if filter_name == "new":
            where_clause = "WHERE status = ?"
            params.append("New")
        elif filter_name == "review_required":
            where_clause = "WHERE review_required = 1 AND status != ?"
            params.append("Replied")
        elif filter_name == "replied":
            where_clause = "WHERE status = ?"
            params.append("Replied")

        sql = (
            "SELECT * FROM messages "
            f"{where_clause} "
            "ORDER BY "
            "CASE WHEN priority = 'High' THEN 0 WHEN priority = 'Medium' THEN 1 ELSE 2 END ASC, "
            "review_required DESC, "
            "id DESC"
        )
        with self._lock:
            rows = self._execute(sql, params).fetchall()
        return [self._format_row(r) for r in rows if r is not None]

    def update_analysis_success(self, msg_id: int, analysis: dict[str, Any]) -> Optional[dict[str, Any]]:
        existing = self.get_message_by_id(msg_id)
        received_ts = (existing or {}).get("receivedAt") or (existing or {}).get("createdAt") or ""
        sla_due_at = self._compute_sla_due_at(analysis["priority"], received_ts)
        with self._lock:
            self._execute(
                """
                UPDATE messages SET
                    status = ?,
                    category = ?,
                    priority = ?,
                    sentiment = ?,
                    recommended_action = ?,
                    details_json = ?,
                    extracted_entities_json = ?,
                    missing_information_json = ?,
                    suggested_reply = ?,
                    suggested_replies_json = ?,
                    review_required = ?,
                    review_reason = ?,
                    sla_due_at = ?,
                    error_message = ''
                WHERE id = ?
                """,
                (
                    "New",
                    analysis["category"],
                    analysis["priority"],
                    analysis["sentiment"],
                    analysis["recommendedAction"],
                    json.dumps(analysis.get("details", [])),
                    json.dumps(analysis.get("extractedEntities", {"names": [], "dates": [], "requestedActions": []})),
                    json.dumps(analysis.get("missingInformation", [])),
                    analysis["suggestedReply"],
                    json.dumps(analysis.get("suggestedReplies", [analysis["suggestedReply"]])),
                    1 if analysis.get("reviewRequired") else 0,
                    analysis.get("reviewReason", ""),
                    sla_due_at,
                    msg_id,
                ),
            )
            self._conn.commit()
        return self.get_message_by_id(msg_id)

    def mark_analysis_failed(self, msg_id: int, error_message: str) -> Optional[dict[str, Any]]:
        with self._lock:
            self._execute(
                """
                UPDATE messages SET
                    status = 'Analysis failed',
                    error_message = ?,
                    review_required = 1,
                    review_reason = ?
                WHERE id = ?
                """,
                (
                    error_message[:500],
                    "Automatic analysis failed. You can retry analysis or review the message manually.",
                    msg_id,
                ),
            )
            self._conn.commit()
        return self.get_message_by_id(msg_id)

    def increment_retry(self, msg_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            self._execute("UPDATE messages SET retry_count = retry_count + 1 WHERE id = ?", (msg_id,))
            self._conn.commit()
        return self.get_message_by_id(msg_id)

    def mark_analysis_failed_review_required(self, msg_id: int, error_message: str = "") -> Optional[dict[str, Any]]:
        return self.mark_analysis_failed(
            msg_id,
            error_message or "Automatic analysis failed after multiple attempts.",
        )

    def update_message_admin(
        self,
        msg_id: int,
        status: Optional[str] = None,
        edited_reply: Optional[str] = None,
        action_completed: Optional[bool] = None,
        reply_mode: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        existing = self.get_message_by_id(msg_id)
        if existing is None:
            return None
        with self._lock:
            if edited_reply is not None:
                self._execute("UPDATE messages SET edited_reply = ? WHERE id = ?", (edited_reply, msg_id))
            if status in ("New", "Replied"):
                replied_at = (
                    datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                    if status == "Replied"
                    else None
                )
                resolved_mode = reply_mode
                if status == "Replied" and not resolved_mode:
                    ai_options = existing.get("suggestedReplies") or []
                    final_text = (edited_reply if edited_reply is not None else existing.get("suggestedReply", "")).strip()
                    if not ai_options:
                        resolved_mode = "manual"
                    elif final_text in [opt.strip() for opt in ai_options]:
                        resolved_mode = "as_is"
                    else:
                        resolved_mode = "edited"
                self._execute(
                    "UPDATE messages SET status = ?, replied_at = ?, reply_mode = ? WHERE id = ?",
                    (status, replied_at, resolved_mode, msg_id),
                )
            if action_completed is not None:
                self._execute(
                    "UPDATE messages SET action_completed = ? WHERE id = ?",
                    (1 if action_completed else 0, msg_id),
                )
            self._conn.commit()
        return self.get_message_by_id(msg_id)

    def close(self) -> None:
        with self._lock:
            self._conn.close()