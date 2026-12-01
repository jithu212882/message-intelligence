# API Documentation

Base URL: `http://127.0.0.1:3000`

> **Note on `DEMO_MODE`**: When `DEMO_MODE=true` in `.env`, admin endpoints (`/admin/messages*`) are accessible without authentication to support the split-screen demo at `/`. Set `DEMO_MODE=false` in production so all admin routes require `ADMIN_PASSWORD`.

---

## 0. Get Public UI Configuration

`GET /config`

Returns whether split-screen demo mode is enabled. Exposes no secrets.

### Response
- **200 OK**: `{ "demoMode": true }`

---

## 1. Submit a Public Message

`POST /messages`

Validates and stores a customer message in SQLite, runs immediate structured analysis, and returns the finalized status (`New` or `Analysis failed`).

### Request
```json
{
  "name": "Priya Nair",
  "email": "priya.nair@abctraders.example",
  "message": "We received the quotation for 50 office chairs. Order #10234."
}
```

### Responses
- **201 Created**: `{ "id": 1, "status": "New", "createdAt": "2026-12-01T05:00:00Z" }`
- **400 Bad Request**: `{ "error": "Message is required." }`

---

## 2. Direct Message Analysis

`POST /analyze`

Runs synchronous analysis and schema validation on `{ "message": "..." }`.

---

## 3. Admin Sign In / Sign Out

- `POST /admin/login`: `{ "password": "..." }` -> sets `HttpOnly` `mi_session` cookie.
- `POST /admin/logout`: clears `mi_session` cookie.

---

## 4. Admin Inbox Endpoints

- `GET /admin/messages?filter=all|new|review_required|replied`: Returns `{ "messages": [...], "counts": { "all": N, "new": N, "review_required": N, "replied": N } }`.
- `GET /admin/messages/{id}`: Returns `{ "message": { ... } }`.
- `POST /admin/messages/{id}/retry`: Re-runs analysis on a failed or existing message.
- `PATCH /admin/messages/{id}`: Updates `{ "status": "Replied", "editedReply": "...", "actionCompleted": true }`.
