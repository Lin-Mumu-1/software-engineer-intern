#!/usr/bin/env bash
# Drives one batch end-to-end through nginx:
# upload -> process -> review -> export -> deliver, printing each step.
# `bash scripts/smoke_test.sh` must pass right after a clean
# `docker compose up --build`.
# TODO: upload data/account_applications.csv, process the batch, approve a
# case through both stages, export, then print the batch counts.

#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

python3 - "${BASE:-http://127.0.0.1:8080}" <<'PY'
import csv
import hashlib
import io
import json
import subprocess
import sys
import time
from pathlib import Path

base = sys.argv[1].rstrip("/")
sample = Path("../data/account_applications.csv").resolve()


def request(path, expected, *arguments):
    result = subprocess.run(
        [
            "curl", "--silent", "--show-error", "--max-time", "35",
            *arguments, "--write-out", "\n%{http_code}", base + path,
        ],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )

    body, status = result.stdout.rsplit("\n", 1)
    if int(status) != expected:
        raise RuntimeError(f"{path}: expected HTTP {expected}, got {status}: {body}")

    return json.loads(body) if body else None


ready = request("/api/ready", 200)
assert ready["ready"] is True

seed = request("/api/batches/sample-batch", 200)
assert seed["accepted"] == 43 and seed["rejected"] == 7
print("Seed batch verified", flush=True)

batch = request("/api/batches", 201, "-F", f"file=@{sample}")
assert batch["accepted"] == 43 and batch["rejected"] == 7
batch_path = f"/api/batches/{batch['batch_id']}"
print("Uploaded batch:", batch["batch_id"], flush=True)

request(batch_path + "/process", 202, "-X", "POST")
deadline = time.monotonic() + 300

while time.monotonic() < deadline:
    counts = request(batch_path, 200)["counts"]
    if counts["pending"] == 0:
        break
    time.sleep(1)
else:
    raise RuntimeError("OCR did not finish within 300 seconds")

assert counts["ocr_done"] + counts["ocr_failed"] == 43
print("OCR finished:", counts, flush=True)

cases = request(batch_path + "/cases?status=ocr_done&page_size=1", 200)["items"]
if not cases:
    raise RuntimeError("No successfully parsed case is available for review")

case = cases[0]
for stage in (1, 2):
    review = request(
        f"/api/cases/{case['id']}/review",
        200,
        "-H", "Content-Type: application/json",
        "-d", json.dumps({"stage": stage, "decision": "approve"}),
    )
    assert review["status"] == f"stage{stage}_approved"
    print(f"Stage {stage} approved:", case["case_ref"], flush=True)

export = request(batch_path + "/export", 200, "-X", "POST")
rows = list(csv.DictReader(io.StringIO(export["csv"])))
assert len(rows) == 1 and rows[0]["case_ref"] == case["case_ref"]

receipt = export["receipt"]
assert receipt["delivery_id"]
assert receipt["idempotency_key"] == export["export_id"]
assert receipt["sha256"] == hashlib.sha256(export["csv"].encode("utf-8")).hexdigest()

request(batch_path + "/export", 204, "-X", "POST")
assert request(batch_path, 200)["counts"]["exported"] == 1

print("Export ID:", export["export_id"])
print("Delivery receipt:", receipt["delivery_id"])
print("PASS: upload, OCR, both reviews, export, and delivery")
PY