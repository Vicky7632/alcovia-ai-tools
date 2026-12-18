import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.permissions import ToolError
from app.tools import search_faqs


DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture
def dataset() -> dict[str, Any]:
    return {
        name: json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("students", "parents", "coaches", "faqs")
    }


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("caller_id", "role"),
    [("ST004", "teen"), ("P004", "parent"), ("C01", "coach")],
)
def test_all_roles_can_search_public_faqs(
    dataset: dict[str, Any],
    caller_id: str,
    role: str,
) -> None:
    result = search_faqs(
        caller_id,
        role,
        {"query": "how long is a mentor session"},
        dataset,
    )

    assert result["data"]["results"][0]["faq_id"] == "F004"


def test_search_is_case_insensitive(dataset: dict[str, Any]) -> None:
    result = search_faqs(
        "ST004",
        "teen",
        {"query": "HOW LONG IS A MENTOR SESSION"},
        dataset,
    )

    assert result["data"]["results"][0]["faq_id"] == "F004"


def test_search_matches_question_and_answer(dataset: dict[str, Any]) -> None:
    question_match = search_faqs(
        "ST004",
        "teen",
        {"query": "How long is a mentor session?"},
        dataset,
    )
    answer_match = search_faqs(
        "ST004",
        "teen",
        {"query": "one-on-one mentor session"},
        dataset,
    )

    assert question_match["data"]["results"][0]["faq_id"] == "F004"
    assert answer_match["data"]["results"][0]["faq_id"] == "F004"


def test_internal_faqs_are_only_visible_to_coaches(
    dataset: dict[str, Any],
) -> None:
    query = {"query": "escalation SLA"}

    coach_result = search_faqs("C01", "coach", query, dataset)
    teen_result = search_faqs("ST004", "teen", query, dataset)
    parent_result = search_faqs("P004", "parent", query, dataset)

    assert [faq["faq_id"] for faq in coach_result["data"]["results"]] == ["F021"]
    assert teen_result == {"ok": True, "data": {"results": []}}
    assert parent_result == {"ok": True, "data": {"results": []}}


def test_no_matches_returns_empty_results(dataset: dict[str, Any]) -> None:
    result = search_faqs(
        "ST004",
        "teen",
        {"query": "unlisted topic"},
        dataset,
    )

    assert result == {"ok": True, "data": {"results": []}}


@pytest.mark.parametrize(
    "args",
    [
        None,
        [],
        {},
        {"query": ""},
        {"query": "   "},
        {"query": 123},
        {"query": "refund", "extra": True},
    ],
)
def test_invalid_arguments_are_rejected(
    dataset: dict[str, Any],
    args: object,
) -> None:
    with pytest.raises(ToolError) as error:
        search_faqs("ST004", "teen", args, dataset)

    assert error.value.code == "invalid_request"


def test_unknown_caller_is_rejected(dataset: dict[str, Any]) -> None:
    with pytest.raises(ToolError) as error:
        search_faqs("UNKNOWN", "teen", {"query": "sessions"}, dataset)

    assert error.value.code == "forbidden"


def test_faq_results_use_a_safe_projection(dataset: dict[str, Any]) -> None:
    test_data = copy.deepcopy(dataset)
    test_data["faqs"][3]["private_note"] = "internal"

    result = search_faqs(
        "ST004",
        "teen",
        {"query": "How long is a mentor session"},
        test_data,
    )

    assert set(result["data"]["results"][0]) == {
        "faq_id",
        "question",
        "answer",
        "updated_at",
    }


def test_newest_updated_duplicate_policy_is_returned_alone(
    dataset: dict[str, Any],
) -> None:
    reschedule_result = search_faqs(
        "ST004",
        "teen",
        {"query": "How do I reschedule a session?"},
        dataset,
    )
    refund_result = search_faqs(
        "ST004",
        "teen",
        {"query": "What is the refund policy?"},
        dataset,
    )
    outdated_answer_search = search_faqs(
        "ST004",
        "teen",
        {"query": "24 hours"},
        dataset,
    )

    assert [faq["faq_id"] for faq in reschedule_result["data"]["results"]] == [
        "F017"
    ]
    assert reschedule_result["data"]["results"][0]["updated_at"] == "2026-09-01"
    assert [faq["faq_id"] for faq in refund_result["data"]["results"]] == ["F018"]
    assert refund_result["data"]["results"][0]["updated_at"] == "2026-07-15"
    assert outdated_answer_search == {"ok": True, "data": {"results": []}}


def test_http_search_faqs_success(client: TestClient) -> None:
    response = client.post(
        "/tools/search_faqs",
        json={
            "caller_id": "ST004",
            "role": "teen",
            "args": {"query": "how long is a mentor session"},
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "data": {
            "results": [
                {
                    "faq_id": "F004",
                    "question": "How long is a mentor session?",
                    "answer": (
                        "A one-on-one mentor session is 45 minutes. "
                        "Coach check-ins are 30 minutes."
                    ),
                    "updated_at": "2026-02-11",
                }
            ]
        },
    }


def test_http_search_faqs_unknown_caller_error(client: TestClient) -> None:
    response = client.post(
        "/tools/search_faqs",
        json={
            "caller_id": "UNKNOWN",
            "role": "teen",
            "args": {"query": "sessions"},
        },
    )

    assert response.json() == {
        "ok": False,
        "error": {
            "code": "forbidden",
            "message": "Caller is not authorized.",
        },
    }
