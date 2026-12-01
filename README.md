# Message Intelligence

An automatic business-message intake and triage system. Customers submit messages through a simple public form (`/`), the backend persists and analyzes each message in the background using structured LLM output with strict schema validation, and administrators review ready-made reports and draft replies in a password-protected inbox (`/admin`).

## Features

- **Split-Screen Demo Mode (`DEMO_MODE=true`) or Separate Admin Mode (`DEMO_MODE=false`)**:
  - When `DEMO_MODE=true`, `/` renders a split-screen workspace: left panel (`~40%`, `"Send a message"`) for submitting messages, and right panel (`~60%`, `"Admin inbox"`) for live triage and viewing reports in the lower detail pane, separated by a 1px vertical border (stacking vertically below `900px`).
  - When `DEMO_MODE=false`, `/` renders only the public `"Send a message"` form, and `/admin` serves the password-protected `"Admin inbox"` behind `ADMIN_PASSWORD`.
- **Immediate Analysis & Retry**: Incoming messages are stored in SQLite and analyzed immediately, with `Analysis failed` status and a `Retry analysis` button if an upstream API error occurs.
- **Strict Schema & Safety Validation**: Every LLM response is validated against a strict JSON schema (`py_validator.py`). Complaints, urgent escalations, unclear messages, legal threats, payment disputes, and refund/cancellation requests are automatically flagged `Review required`. Replies are never sent automatically.
- **Admin Inbox**:
  - Auto-refreshes every 4 seconds without a page reload.
  - Sorts `High` priority and `Review required` messages first.
  - Filters by `All`, `New`, `Review required`, and `Replied` with live counts.
  - Detail report with original message, category, priority, customer sentiment, recommended action, extracted details, editable suggested reply, one-click `Copy reply`, and `Approve & send reply`.

## Setup

1. **Requirements**: Python `3.11+` (`pip install -r requirements.txt`).
2. **Configure environment**:
   ```bash
   cp .env.example .env
   ```
   Edit `.env` and set `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY`, `ADMIN_PASSWORD`, `DEMO_MODE`, and `PORT`.

## Run

```bash
uvicorn main:app --host 127.0.0.1 --port 3000
```

- Public form (and split-screen in `DEMO_MODE=true`): `http://127.0.0.1:3000/`
- Admin dashboard: `http://127.0.0.1:3000/admin`
- Interactive OpenAPI docs: `http://127.0.0.1:3000/docs`

## Tests

```bash
python -m pytest -v test/test_python_app.py
```

## Evaluation

```bash
python -m scripts.evaluate
```
