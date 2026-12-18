from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictStr

from app.data_store import load_dataset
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


@app.exception_handler(RequestValidationError)
async def invalid_request_handler(
    _request: Request,
    _error: RequestValidationError,
) -> JSONResponse:
    response = ToolError("invalid_request", "Invalid request.")
    return JSONResponse(status_code=400, content=response.to_response())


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
