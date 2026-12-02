---
title: Message Intelligence
emoji: 📬
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
---

# Message Intelligence

An automatic business-message intake and triage system. Customers submit messages through a simple public form (`/`), the backend persists and analyzes each message in the background using structured LLM output with strict schema validation, and administrators review ready-made reports and draft replies in a password-protected inbox (`/admin`).

## Problem

Customer-facing teams receive high volumes of unstructured emails and contact-form messages—ranging from quotation requests and order inquiries to urgent escalations and billing disputes. Manually reading, categorizing, prioritizing, and drafting responses for every message slows response times and risks missing urgent issues.

## Features

- **Split-Screen Demo Mode (`DEMO_MODE=true`) or Separate Admin Mode (`DEMO_MODE=false`)**:
  - When `DEMO_MODE=true`, `/` renders a split-screen workspace: left panel (`~40%`, `"Send a message"`) for submitting messages, and right panel (`~60%`, `"Admin inbox"`) for live triage and viewing reports in the lower detail pane, separated by a 1px vertical border (stacking vertically below `900px`).
  - When `DEMO_MODE=false`, `/` renders only the public `"Send a message"` form, and `/admin` serves the password-protected `"Admin inbox"` behind `ADMIN_PASSWORD`.
- **Automatic Background Analysis**: Incoming messages are stored immediately in SQLite with status `Analysis pending` and analyzed asynchronously with up to 3 automatic retries on failure. There is no manual Analyze button anywhere.
- **Strict Schema & Safety Validation**: Every LLM response is validated against a strict JSON schema (`validator.js`). Complaints, urgent escalations, unclear messages, legal threats, payment disputes, and refund/cancellation requests are automatically flagged `Review required`. Replies are never sent automatically.
- **Admin Inbox**:
  - Auto-refreshes every 10 seconds without a page reload.
  - Sorts `High` priority and `Review required` messages first.
  - Highlights newly arrived messages with a plain `New` status label (no animations).
  - Filters by `All`, `New`, `Review required`, and `Replied`.
  - Detail report with original message, category, priority, customer sentiment, recommended action, extracted details, editable suggested reply, one-click `Copy reply`, and `Mark as replied`.
- **Flat Enterprise UI**: High-contrast `#FFFFFF` / `#111111` / `#1A56DB` palette, 1px borders, rectangular 2px tags, urgency-only colored tags, responsive layout, and zero decorative icons or technical jargon in the UI.

## Architecture

```text
Public Form (/) ──POST /messages──▶ server.js ──▶ SQLite (db.js: "Analysis pending")
                                        │
                                        ▼ (background, up to 3 retries)
                                     llm.js (OpenAI / Gemini structured JSON)
                                        │
                                        ▼
                                  validator.js (strict schema + safety rules)
                                        │
                                        ▼
Admin Dashboard (/admin) ◀──GET/PATCH /admin/messages── SQLite ("New" / "Replied")
```

### Key Files (Python FastAPI)
- `main.py` — FastAPI server, static UI routing, auth, and REST API endpoints (`uvicorn main:app --port 3000`).
- `py_config.py` — `.env` loader (`python-dotenv`) and runtime configuration.
- `py_db.py` — SQLite persistence via Python's built-in `sqlite3`.
- `py_llm.py` — Structured-output LLM client (`gpt-4o-mini` / Gemini Flash) with retry logic.
- `py_validator.py` — Strict schema validation and deterministic safety rules.
- `index.html`, `app.js` — Public message submission form (and split-screen admin view when `DEMO_MODE=true`).
- `admin.html`, `admin.js` — Standalone password-protected admin inbox UI (`/admin`).
- `styles.css` — Shared flat enterprise stylesheet.

## Setup

1. **Requirements**: Python `3.11+` (`pip install -r requirements.txt`).
2. **Configure environment**:
   ```bash
   cp .env.example .env
   ```
   Edit `.env` and set:
   - `LLM_PROVIDER` (`openai` or `gemini`)
   - `LLM_MODEL` (e.g. `gpt-4o-mini` or `gemini-2.0-flash`)
   - `LLM_API_KEY` (your provider API key)
   - `ADMIN_PASSWORD` (password for `/admin` when `DEMO_MODE=false`)
   - `DEMO_MODE` (`true` for split-screen demo at `/`, `false` for production auth)
   - `PORT` (default `3000`)

## Security Trade-off (`DEMO_MODE`)

- **`DEMO_MODE=true`** is intended strictly for local evaluation and live demos: it displays the `"Admin inbox"` alongside the sender form at `/` and disables authentication on `/admin/messages*` endpoints so reviewers can see automatic background analysis immediately without logging in.
- **Do not deploy `DEMO_MODE=true` to a public or production environment**, as anyone who can reach the server can read all customer messages, extracted details, and update message statuses.
- Set **`DEMO_MODE=false`** in `.env` for production use so `/` exposes only the sender form and all admin UI/API routes require `ADMIN_PASSWORD`.

## Run

Start the Python FastAPI server:
```bash
uvicorn main:app --host 127.0.0.1 --port 3000
```

- Public form (and split-screen in `DEMO_MODE=true`): `http://127.0.0.1:3000/`
- Admin dashboard: `http://127.0.0.1:3000/admin`
- Interactive OpenAPI docs: `http://127.0.0.1:3000/docs`

### Live Inbox Simulation

With the server running, populate the admin inbox live using the 30-message test dataset:
```bash
python -m scripts.simulate
```
Customize target URL or delay between messages with `BASE_URL` and `DELAY_SECONDS` (default `2.0` s).

## Tests

Run the Python pytest suite (uses mocked LLM and in-memory SQLite):
```bash
python -m pytest -v test/test_python_app.py
```

## Evaluation

Run the 30-message evaluation suite and generate `evaluation_report.md`:
```bash
python -m scripts.evaluate
```

## Limitations

- Single-node SQLite database (`data/messages.db`) is intended for small-to-medium internal teams rather than multi-region horizontal scaling.
- Admin authentication uses a single shared `ADMIN_PASSWORD` rather than per-user accounts.
- Without a valid `LLM_API_KEY` configured, background analysis retries 3 times and falls back to `Review required` for manual handling.