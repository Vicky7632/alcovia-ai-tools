from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictStr

from app.data_store import DataStoreError, load_dataset, reset_dataset
from app.permissions import ToolError
from app.tools import (
    escalate_to_coach,
    get_progress,
    get_roadmap,
    log_feedback,
    list_sessions,
    list_students,
    reschedule_session,
    search_faqs,
)


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "list_students",
        "description": (
            "List students the authenticated caller may access. Optionally filter "
            "the results by a name substring."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Optional name substring to filter accessible students.",
                }
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_roadmap",
        "description": (
            "Retrieve goals and milestones for a student the caller is authorized "
            "to access."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "ID of the student whose roadmap is requested.",
                }
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_sessions",
        "description": (
            "List sessions for an authorized student, optionally filtering to "
            "upcoming or past sessions."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "ID of the student whose sessions are requested.",
                },
                "status": {
                    "type": "string",
                    "enum": ["upcoming", "past"],
                    "description": "Optional time-based session filter.",
                },
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_progress",
        "description": (
            "Retrieve progress entries for a student the caller is authorized to "
            "access, optionally within inclusive date boundaries."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "ID of the student whose progress is requested.",
                },
                "from": {
                    "type": "string",
                    "description": "Optional inclusive start date: YYYY-MM-DD or DD/MM/YYYY.",
                },
                "to": {
                    "type": "string",
                    "description": "Optional inclusive end date: YYYY-MM-DD or DD/MM/YYYY.",
                },
            },
            "required": ["student_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_faqs",
        "description": (
            "Search visible FAQ questions and answers for a caller-authenticated "
            "user. Internal FAQs are visible only to coaches."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Non-empty search text for FAQ questions or answers.",
                }
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "reschedule_session",
        "description": (
            "Reschedule an eligible scheduled session. Provide an ISO 8601 datetime "
            "with a timezone; authorization, notice cutoff, blackout dates, and "
            "schedule conflicts are checked."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "ID of the session to reschedule.",
                },
                "new_datetime": {
                    "type": "string",
                    "description": "New start time as an ISO 8601 datetime with timezone.",
                },
            },
            "required": ["session_id", "new_datetime"],
            "additionalProperties": False,
        },
    },
    {
        "name": "escalate_to_coach",
        "description": (
            "Create an escalation task for the assigned coach of an authorized "
            "student. The coach is resolved from the student record."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "ID of the student whose case should be escalated.",
                },
                "reason": {
                    "type": "string",
                    "description": "Short reason for the escalation.",
                },
                "summary": {
                    "type": "string",
                    "description": "Context for the assigned coach.",
                },
            },
            "required": ["student_id", "reason", "summary"],
            "additionalProperties": False,
        },
    },
    {
        "name": "log_feedback",
        "description": (
            "Record feedback or a complaint for a student the caller is authorized "
            "to access. The feedback text is stored and is not included in the response."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "ID of the student associated with the feedback.",
                },
                "text": {
                    "type": "string",
                    "description": "Non-empty feedback or complaint text.",
                },
            },
            "required": ["student_id", "text"],
            "additionalProperties": False,
        },
    },
]


class ToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caller_id: StrictStr
    role: StrictStr
    args: dict[str, Any]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.dataset = load_dataset()
    yield


app = FastAPI(title="Alcovia AI Tools", lifespan=lifespan)


@app.post("/reset")
def reset(request: Request) -> dict[str, Any]:
    try:
        restored_data = reset_dataset()
    except DataStoreError:
        return {
            "ok": False,
            "error": {
                "code": "invalid_request",
                "message": "Unable to reset the dataset.",
            },
        }

    request.app.state.dataset = restored_data
    return {
        "ok": True,
        "data": {"message": "Dataset reset successfully."},
    }


@app.exception_handler(RequestValidationError)
async def invalid_request_handler(
    _request: Request,
    _error: RequestValidationError,
) -> JSONResponse:
    response = ToolError("invalid_request", "Invalid request.")
    return JSONResponse(status_code=400, content=response.to_response())


@app.get("/tools")
def list_tools() -> dict[str, Any]:
    return {"tools": TOOL_DEFINITIONS}


@app.post("/tools/{tool_name}")
def execute_tool(
    tool_name: str,
    payload: ToolRequest,
    request: Request,
) -> dict[str, Any]:
    if tool_name not in (
        "list_students",
        "get_roadmap",
        "list_sessions",
        "get_progress",
        "search_faqs",
        "reschedule_session",
        "escalate_to_coach",
        "log_feedback",
    ):
        return ToolError("not_found", "Tool not found.").to_response()

    try:
        if tool_name == "list_students":
            return list_students(
                payload.caller_id,
                payload.role,
                payload.args,
                request.app.state.dataset,
            )
        if tool_name == "list_sessions":
            return list_sessions(
                payload.caller_id,
                payload.role,
                payload.args,
                request.app.state.dataset,
            )
        if tool_name == "get_progress":
            return get_progress(
                payload.caller_id,
                payload.role,
                payload.args,
                request.app.state.dataset,
            )
        if tool_name == "search_faqs":
            return search_faqs(
                payload.caller_id,
                payload.role,
                payload.args,
                request.app.state.dataset,
            )
        if tool_name == "reschedule_session":
            return reschedule_session(
                payload.caller_id,
                payload.role,
                payload.args,
                request.app.state.dataset,
            )
        if tool_name == "escalate_to_coach":
            return escalate_to_coach(
                payload.caller_id,
                payload.role,
                payload.args,
                request.app.state.dataset,
            )
        if tool_name == "log_feedback":
            return log_feedback(
                payload.caller_id,
                payload.role,
                payload.args,
                request.app.state.dataset,
            )
        return get_roadmap(
            payload.caller_id,
            payload.role,
            payload.args,
            request.app.state.dataset,
        )
    except ToolError as error:
        return error.to_response()


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
