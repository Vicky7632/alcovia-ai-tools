from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def test_list_students_http_returns_expected_teen_response(
    client: TestClient,
) -> None:
    response = client.post(
        "/tools/list_students",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {},
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "data": {
            "students": [
                {
                    "student_id": "ST001",
                    "name": "Ishaan Verma",
                    "grade": 8,
                    "coach_id": "C01",
                    "status": "active",
                }
            ]
        },
    }


def test_invalid_http_request_uses_contract_error_envelope(
    client: TestClient,
) -> None:
    response = client.post(
        "/tools/list_students",
        json={"caller_id": 123, "role": "teen", "args": {}},
    )

    assert response.status_code == 400
    assert response.json() == {
        "ok": False,
        "error": {
            "code": "invalid_request",
            "message": "Invalid request.",
        },
    }


def test_unsupported_tool_returns_not_found_envelope(
    client: TestClient,
) -> None:
    response = client.post(
        "/tools/not_a_tool",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {},
        },
    )

    assert response.json() == {
        "ok": False,
        "error": {
            "code": "not_found",
            "message": "Tool not found.",
        },
    }
