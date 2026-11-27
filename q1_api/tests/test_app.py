"""Module 1 tests. Replace the smoke test below with your real suite.

Required by Q1.3:
- a CSV with dirty rows (accepted/rejected counts + per-row reasons)
- the happy-path lifecycle: upload -> stage 1 review -> stage 2 review
- at least three invalid transitions -> 409
"""

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.database import transition_case
from app.main import app
from app.workflow import Status


SAMPLE_CSV = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "account_applications.csv"
)


@pytest.fixture
def api(monkeypatch):
    # Each test gets its own database. Never clear the development database.
    test_database = f"gekko_q1_test_{uuid4().hex}"
    monkeypatch.setenv("MONGO_DB", test_database)

    with TestClient(app) as client:
        collection = app.state.batches
        mongo = collection.database.client
        mongo.admin.command("ping")

        try:
            yield client, collection
        finally:
            mongo.drop_database(test_database)


@pytest.fixture
def sample(api):
    client, collection = api

    with SAMPLE_CSV.open("rb") as csv_file:
        response = client.post(
            "/api/batches",
            files={"file": (SAMPLE_CSV.name, csv_file, "text/csv")},
        )

    assert response.status_code == 201, response.text
    batch = response.json()
    cases_url = f"/api/batches/{batch['batch_id']}/cases"

    response = client.get(cases_url, params={"page_size": 1})
    assert response.status_code == 200

    case_id = response.json()["items"][0]["id"]
    return client, collection, batch, case_id


def review(client, case_id, stage, decision):
    return client.post(
        f"/api/cases/{case_id}/review",
        json={"stage": stage, "decision": decision},
    )


def test_sample_import_and_rejection_reasons(sample):
    client, _, batch, _ = sample

    assert batch["accepted"] == 43
    assert batch["rejected"] == 7

    reasons = {
        item["row"]: item["reason"]
        for item in batch["rejections"]
    }

    assert set(reasons) == {6, 13, 18, 19, 28, 41, 48}

    for row in (6, 19, 28):
        assert "dob" in reasons[row]

    for row in (13, 41):
        assert "applicant_name" in reasons[row]

    for row in (18, 48):
        assert "duplicate case_ref" in reasons[row]

    detail = client.get(f"/api/batches/{batch['batch_id']}")
    assert detail.status_code == 200
    assert detail.json()["counts"]["pending"] == 43


def test_filter_and_pagination(sample):
    client, _, batch, _ = sample
    url = f"/api/batches/{batch['batch_id']}/cases"

    response = client.get(
        url,
        params={"status": "pending", "page": 2, "page_size": 2},
    )
    assert response.status_code == 200

    page = response.json()
    assert page["total"] == 43
    assert [case["case_ref"] for case in page["items"]] == [
        "APPL-2026-0003",
        "APPL-2026-0004",
    ]

    empty = client.get(url, params={"status": "ocr_done"}).json()
    assert empty["total"] == 0
    assert empty["items"] == []


def test_successful_lifecycle(sample):
    client, collection, batch, case_id = sample

    # Q2 will trigger OCR and export. Here we test the Q1 state machine.
    transition_case(collection, case_id, Status.OCR_DONE)

    first = review(client, case_id, 1, "approve")
    assert first.status_code == 200
    assert first.json()["status"] == "stage1_approved"

    second = review(client, case_id, 2, "approve")
    assert second.status_code == 200
    assert second.json()["status"] == "stage2_approved"

    transition_case(collection, case_id, Status.EXPORTED)

    batch_url = f"/api/batches/{batch['batch_id']}"
    counts = client.get(batch_url).json()["counts"]
    assert counts["exported"] == 1
    assert counts["pending"] == 42


def test_stage_two_before_stage_one_returns_409(sample):
    client, collection, _, case_id = sample
    transition_case(collection, case_id, Status.OCR_DONE)

    response = review(client, case_id, 2, "approve")

    assert response.status_code == 409
    assert "stage1_approved" in response.json()["detail"]


def test_review_after_ocr_failure_returns_409(sample):
    client, collection, _, case_id = sample
    transition_case(collection, case_id, Status.OCR_FAILED)

    response = review(client, case_id, 1, "approve")

    assert response.status_code == 409
    assert "ocr_failed" in response.json()["detail"]


def test_repeated_stage_one_returns_409(sample):
    client, collection, _, case_id = sample
    transition_case(collection, case_id, Status.OCR_DONE)

    assert review(client, case_id, 1, "approve").status_code == 200

    repeated = review(client, case_id, 1, "approve")
    assert repeated.status_code == 409


@pytest.mark.parametrize("stage", [1, 2])
def test_rejection_is_terminal(sample, stage):
    client, collection, batch, case_id = sample
    transition_case(collection, case_id, Status.OCR_DONE)

    if stage == 2:
        assert review(client, case_id, 1, "approve").status_code == 200

    rejected = review(client, case_id, stage, "reject")
    assert rejected.status_code == 200
    assert rejected.json()["status"] == f"stage{stage}_rejected"

    for next_stage in (1, 2):
        assert review(client, case_id, next_stage, "approve").status_code == 409

    url = f"/api/batches/{batch['batch_id']}/cases"
    approved = client.get(url, params={"status": "stage2_approved"})
    assert approved.json()["total"] == 0


def test_invalid_header_returns_422(api):
    client, collection = api

    response = client.post(
        "/api/batches",
        files={"file": ("invalid.csv", b"wrong,columns\none,two\n", "text/csv")},
    )

    assert response.status_code == 422
    assert "Row 1" in response.json()["detail"]
    assert collection.count_documents({}) == 0