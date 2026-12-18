# Alcovia AI Tools

## Overview

A FastAPI backend tool layer for an AI assistant—not a chatbot or an LLM integration. It exposes eight tools: `list_students`, `get_roadmap`, `list_sessions`, `get_progress`, `search_faqs`, `reschedule_session`, `escalate_to_coach`, and `log_feedback`.

## Stack and setup

Requires Python 3.10 or newer (Python 3.12 is used in development), FastAPI, Pydantic, Uvicorn, JSON files, and pytest.

In Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Run and test

From the project directory, start the API with:

```powershell
python -m app.main
```

The API is available at `http://127.0.0.1:8000`. The dataset is loaded at application startup.

Run the full test suite with:

```powershell
python -B -m pytest -p no:cacheprovider -q
```

## API

- `GET /tools` returns tool descriptions and argument schemas.
- `POST /tools/{tool_name}` runs a tool.
- `POST /reset` restores the dataset and clears the action log.

Example request:

```http
POST /tools/list_students
Content-Type: application/json

{
  "caller_id": "ST001",
  "role": "teen",
  "args": {}
}
```

Successful tool responses use `{"ok": true, "data": ...}`; failures use `{"ok": false, "error": {"code": ..., "message": ...}}`. Tool errors use `forbidden`, `not_found`, `invalid_request`, or `needs_clarification`. Invalid HTTP request bodies receive HTTP 400; tool and reset errors use HTTP 200.

`caller_id` identifies a record in the dataset, and `role` must match that identity. Supported roles are `teen`, `parent`, and `coach`. Teens may access their own student record, parents their linked children, and coaches their assigned students.

## Data and persistence

The nine JSON source files are in `data/`. The loader creates a local `data_original/` snapshot on first startup if one does not exist; `.gitignore` excludes this directory, so the snapshot is not committed by default. Reset restores the current data files from that snapshot and empties `actions_log.jsonl`. Successful actions are recorded in the action log.
