from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


class MessageDatabase:
    def __init__(self, db_path: str) -> None:
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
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
                "error_message": "TEXT",
                "action_completed": "INTEGER NOT NULL DEFAULT 0",
                "replied_at": "TEXT",
            }
            for col_name, col_type in migrations.items():
                if col_name not in existing_cols:
                    self._conn.execute(f"ALTER TABLE messages ADD COLUMN {col_name} {col_type}")
            self._conn.commit()

    @staticmethod
    def _format_row(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
        if row is None:
            return None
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
            "reviewRequired": bool(row["review_required"]),
            "reviewReason": row["review_reason"] or "",
            "errorMessage": row["error_message"] or "",
            "actionCompleted": bool(row["action_completed"]),
            "repliedAt": row["replied_at"] or "",
            "retryCount": row["retry_count"],
        }

    def create_message(self, name: str, email: str, message: str) -> dict[str, Any]:
        created_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages (name, email, message, created_at, status) VALUES (?, ?, ?, ?, ?)",
                (name.strip(), email.strip(), message.strip(), created_at, "Analysis pending"),
            )
            self._conn.commit()
            msg_id = int(cur.lastrowid)
        result = self.get_message_by_id(msg_id)
        assert result is not None
        return result

    def get_message_by_id(self, msg_id: int) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
        return self._format_row(row)

    def get_counts(self) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute("SELECT status, review_required FROM messages").fetchall()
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
            rows = self._conn.execute(sql, params).fetchall()
        return [self._format_row(r) for r in rows if r is not None]

    def update_analysis_success(self, msg_id: int, analysis: dict[str, Any]) -> Optional[dict[str, Any]]:
        with self._lock:
            self._conn.execute(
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
                    review_required = ?,
                    review_reason = ?,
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
                    1 if analysis.get("reviewRequired") else 0,
                    analysis.get("reviewReason", ""),
                    msg_id,
                ),
            )
            self._conn.commit()
        return self.get_message_by_id(msg_id)

    def mark_analysis_failed(self, msg_id: int, error_message: str) -> Optional[dict[str, Any]]:
        with self._lock:
            self._conn.execute(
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
            self._conn.execute("UPDATE messages SET retry_count = retry_count + 1 WHERE id = ?", (msg_id,))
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
    ) -> Optional[dict[str, Any]]:
        if self.get_message_by_id(msg_id) is None:
            return None
        with self._lock:
            if edited_reply is not None:
                self._conn.execute("UPDATE messages SET edited_reply = ? WHERE id = ?", (edited_reply, msg_id))
            if status in ("New", "Replied"):
                replied_at = (
                    datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                    if status == "Replied"
                    else None
                )
                self._conn.execute(
                    "UPDATE messages SET status = ?, replied_at = ? WHERE id = ?",
                    (status, replied_at, msg_id),
                )
            if action_completed is not None:
                self._conn.execute(
                    "UPDATE messages SET action_completed = ? WHERE id = ?",
                    (1 if action_completed else 0, msg_id),
                )
            self._conn.commit()
        return self.get_message_by_id(msg_id)

    def close(self) -> None:
        with self._lock:
            self._conn.close()
