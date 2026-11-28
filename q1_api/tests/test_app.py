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


def test_q2_ocr_and_delivery(sample, monkeypatch):
    import csv
    import io
    import json

    import httpx

    from app import integrations

    client, collection, batch, first_id = sample
    batch_id = batch["batch_id"]
    calls = {"ocr": 0, "delivery": []}
    bad_scans = []

    def handler(request):
        if request.url.path == "/ocr/parse":
            calls["ocr"] += 1
            body = json.loads(request.content)

            if "badscan" in body["image_ref"].lower():
                bad_scans.append(body["case_id"])
                return httpx.Response(422, json={"error": "unreadable image"})

            return httpx.Response(
                200,
                json={
                    "id_number": "TEST-ID-0001",
                    "full_name": "Test Applicant",
                    "dob": "1990-01-01",
                    "issue_date": "2020-01-01",
                    "confidence": 0.95,
                },
            )

        assert request.url.path == "/ingest"
        key = request.headers["Idempotency-Key"]
        calls["delivery"].append((key, request.content))

        if len(calls["delivery"]) == 1:
            raise httpx.ReadTimeout("response lost", request=request)

        return httpx.Response(
            200,
            json={"delivery_id": "DLV-0001", "idempotency_key": key},
        )

    monkeypatch.setattr(
        integrations,
        "new_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setenv("REMOTE_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("RETRY_BACKOFF_SECONDS", "0")

    process_url = f"/api/batches/{batch_id}/process"
    export_url = f"/api/batches/{batch_id}/export"

    assert client.post(process_url).status_code == 202

    detail = client.get(f"/api/batches/{batch_id}").json()
    assert detail["counts"]["pending"] == 0
    assert detail["counts"]["ocr_done"] == 38
    assert detail["counts"]["ocr_failed"] == 5
    assert calls["ocr"] == 43
    assert len(set(bad_scans)) == 5

    failed = client.get(
        f"/api/batches/{batch_id}/cases",
        params={"status": "ocr_failed"},
    ).json()["items"]
    assert all("unreadable image" in case["ocr_failure_reason"] for case in failed)

    # Processing a finished batch must not call OCR again.
    assert client.post(process_url).status_code == 202
    assert calls["ocr"] == 43

    assert review(client, first_id, 1, "approve").status_code == 200
    assert review(client, first_id, 2, "approve").status_code == 200

    exported = client.post(export_url)
    assert exported.status_code == 200
    body = exported.json()
    assert body["receipt"]["delivery_id"] == "DLV-0001"

    rows = list(csv.DictReader(io.StringIO(body["csv"])))
    assert len(rows) == 1
    assert rows[0]["case_ref"] == "APPL-2026-0001"
    assert rows[0]["ocr_full_name"] == "Test Applicant"

    # The retry must reuse both the identity and the exact file bytes.
    assert len(calls["delivery"]) == 2
    assert calls["delivery"][0] == calls["delivery"][1]
    assert calls["delivery"][0][0] == body["export_id"]

    saved = collection.find_one({"_id": batch_id})
    assert saved["exports"][0]["receipt"]["delivery_id"] == "DLV-0001"

    assert client.post(export_url).status_code == 204
    assert len(calls["delivery"]) == 2


def test_q2_failed_delivery_is_resumable(sample, monkeypatch):
    import httpx

    from app import integrations

    client, collection, batch, case_id = sample
    batch_id = batch["batch_id"]
    export_url = f"/api/batches/{batch_id}/export"
    sent = []

    # Arrange a final-approved case using the Q1 state machine.
    transition_case(collection, case_id, Status.OCR_DONE)
    assert review(client, case_id, 1, "approve").status_code == 200
    assert review(client, case_id, 2, "approve").status_code == 200

    def handler(request):
        key = request.headers["Idempotency-Key"]
        sent.append((key, request.content))

        if len(sent) == 1:
            return httpx.Response(500, text="temporarily unavailable")

        return httpx.Response(
            200,
            json={"delivery_id": "DLV-recovered", "idempotency_key": key},
        )

    monkeypatch.setattr(
        integrations,
        "new_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setenv("REMOTE_MAX_ATTEMPTS", "1")

    assert client.post(export_url).status_code == 503

    saved = collection.find_one({"_id": batch_id})
    assert len(saved["exports"]) == 1
    assert saved["exports"][0]["receipt"] is None

    recovered = client.post(export_url)
    assert recovered.status_code == 200
    assert recovered.json()["receipt"]["delivery_id"] == "DLV-recovered"
    assert sent[0] == sent[1]

    # A different export must receive a different identity.
    another = next(case for case in saved["cases"] if case["id"] != case_id)
    transition_case(collection, another["id"], Status.OCR_DONE)
    assert review(client, another["id"], 1, "approve").status_code == 200
    assert review(client, another["id"], 2, "approve").status_code == 200
    later = client.post(export_url)
    assert later.status_code == 200
    assert later.json()["export_id"] != recovered.json()["export_id"]
    assert sent[2][0] != sent[0][0]

    assert client.post(export_url).status_code == 204


def test_q2_ocr_retry_limit(sample, monkeypatch):
    import httpx

    from app import integrations

    client, _, batch, _ = sample
    attempts = 0

    def handler(request):
        nonlocal attempts
        attempts += 1
        return httpx.Response(500, text="temporary OCR error")

    monkeypatch.setattr(
        integrations,
        "new_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setenv("REMOTE_MAX_ATTEMPTS", "2")
    monkeypatch.setenv("RETRY_BACKOFF_SECONDS", "0")

    batch_id = batch["batch_id"]
    assert client.post(f"/api/batches/{batch_id}/process").status_code == 202

    detail = client.get(f"/api/batches/{batch_id}").json()
    assert detail["counts"]["pending"] == 0
    assert detail["counts"]["ocr_failed"] == 43
    assert attempts == 43 * 2

    failed = client.get(
        f"/api/batches/{batch_id}/cases",
        params={"status": "ocr_failed", "page_size": 100},
    ).json()["items"]

    assert all("after 2 attempts" in case["ocr_failure_reason"] for case in failed)