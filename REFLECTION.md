# Implementation reflection

Complete each section before submission. Replace bracketed prompts with decisions, measurements, or evidence. Use `Not completed` or `Not measured` where applicable, and explain the gap.

## 1. Design decisions

| Decision | Rationale |
|---|---|
| Database | I chose MongoDB with PyMongo. Each batch stores its cases, rejection reasons, and export records in one document, so the API can read progress in one query and guard a state transition with an atomic update that checks the prior state. The API accepts CSV uploads through the `file` field in `multipart/form-data`, which works with curl and Swagger UI and lets the API enforce the file size limit and report parsing errors. |
| Background OCR processing | `POST /api/batches/{id}/process` schedules a FastAPI `BackgroundTasks` job and returns HTTP `202`. Clients poll `GET /api/batches/{id}`. The worker processes `pending` cases and saves each OCR result and status in one update. After an API restart, calling `/process` on the same batch resumes the remaining cases and preserves completed results. An in-process lock guards duplicate jobs for the same batch. The tested deployment uses one worker. |
| Review state machine | `q1_api/app/workflow.py` defines statuses, allowed prior states, and review outcomes. `database.transition_case()` updates a case only when its ID and current state match. Invalid transitions return HTTP `409`. Rejected cases are excluded from subsequent review and export. |
| Delivery idempotency key | Reserving cases for export stores a unique `export_id` and its export record in MongoDB. The client uses this ID as the `Idempotency-Key`. Retries reuse the ID, filename, and CSV content. A new export receives a new ID. The API saves the receipt to its export record. |

For local use without Docker, start MongoDB and both mock services. From `q1_api/`, run `uvicorn app.main:app`. The API reads `MONGO_URL`, `MONGO_DB`, `OCR_URL`, and `ONBOARDING_URL` to override its defaults. The default OCR URL is `http://127.0.0.1:9100/ocr/parse`, and the default account-opening URL is `http://127.0.0.1:9200/ingest`. For Compose configuration, see [RUNBOOK.md](q3_deploy/RUNBOOK.md).

## 2. Mock observations and retry configuration

| Item | Measurement or decision |
|---|---|
| Observed OCR failure rates | The local measurement used 43 valid sample cases with `OCR_FAIL_RATE=0.20`, `OCR_HANG_RATE=0.10`, `OCR_HANG_SECONDS=20`, and seed `42`. Grouping the 63 attempts from `/debug/requests` by `outcome` returned 35 `ok` (55.6%), 13 `error_500` (20.6%), 10 `hang` (15.9%), and 5 `unreadable` (7.9%). The batch finished with 35 successful and 8 failed cases. Five scans were unreadable and three cases exhausted their attempts. Batch ID `cf401afcaead480b94df2a99119a6f4c`. |
| OCR timeout | `OCR_TIMEOUT_SECONDS=2`. Successful mock responses arrived within this timeout, and the mock's 20-second delay triggered a retry. The timeout bounds how long a delayed response holds up processing. Production latency was `Not measured`. |
| Retry limit | `REMOTE_MAX_ATTEMPTS=3` includes the first request. `RETRY_BACKOFF_SECONDS=0.25` gives waits of 0.25 and 0.5 seconds before the two retries. Transport errors and HTTP `5xx` trigger retries. The API records HTTP `422` as a failure immediately. Account-opening delivery uses the same attempt and backoff settings with a default timeout of 2 seconds. |
| Exhausted retries | The API sets `ocr_failed` and saves the attempt count and final error in `ocr_failure_reason` when retries run out. Staff can inspect these cases with `GET /api/batches/{id}/cases?status=ocr_failed`. In the measurement run, two of the three exhausted cases ended with a read timeout and one with HTTP `500`. Resume interrupted `pending` cases in the same batch. After the service recovers or the image reference is corrected, upload affected `ocr_failed` rows as a new batch. |

## 3. Verification evidence

Provide command output, excerpts, or links to artifacts for each check.

- **Q1 and regression tests.** The rerun installed `requirements.txt` in a fresh Python 3.11 virtual environment. Running `python -m pytest q1_api/` from the root passed 9 tests on the Q1 commit (`9d2fd72`) and 12 tests on the local submission snapshot. The sample import accepted 43 rows and rejected 7. Invalid-transition tests verified HTTP `409` for attempting stage 2 before stage 1, reviewing a failed OCR case, and repeating stage 1.
- **Q3 deployment and proxy checks.** All five services became healthy starting from an empty database. The bad scan sent through `/ocr/parse` returned `422`, and a 10 MiB upload returned `413`. With OCR delayed by 20 seconds, nginx returned `504` after about 10 seconds. When MongoDB was stopped, `/api/health` returned `200` and `/api/ready` returned `503`. Readiness returned to `200` after MongoDB restarted.

### OCR recovery

The comparison used the same CSV in a clean batch (`8646d7878d804784862cd70300aba7ec`) and a recovery batch (`6f3552d5affb408f86e7d269def84bf1`). Random faults were disabled for the clean run. The interrupted run used a 10% hang rate, a 20-second delay, and seed 42. The API worker was terminated after `/debug/requests` showed the second case had reached `hang`. After restarting the API and running the OCR mock with random faults disabled, `/process` was called again on the interrupted batch.

Excerpts from `/debug/requests` show that the same case completed after the restart.

```text
Before stop  seq=1 case_id=435326ea48b445b0814294f82fb2d6dc image_ref=id_scan_0001.jpg outcome=ok
Before stop  seq=2 case_id=582455367c844c5684779fdf269d518f image_ref=id_scan_0002.jpg outcome=hang
After restart seq=1 case_id=582455367c844c5684779fdf269d518f image_ref=id_scan_0002.jpg outcome=ok
```

At interruption, one case was `ocr_done` and 42 were `pending`. The resumed run requested exactly 42 distinct cases, returning 37 `ok` and 5 `unreadable` outcomes. Both batches finished with 38 `ocr_done`, 5 `ocr_failed`, and 0 `pending`. Comparing status, OCR fields, and failure reason for all 43 cases by `case_ref` returned `finalStatesMatch: true`.

### Account-opening submission

Both end-to-end runs set the account-opening mock to delay its first reply by 4 seconds after ingestion. The client timed out after 2 seconds. Each mock instance returned one record from `/debug/deliveries` for its export.

| Environment | Idempotency key | Delivery ID | Attempts | Ingestion records |
|---|---|---|---:|---:|
| Local, without Docker | `b7b642de9ba14bff8d5804e5e4de4596` | `DLV-0001` | 2 | 1 |
| Isolated Compose deployment | `c9c548df36a3481d83b61fefbf0528ac` | `DLV-0001` | 2 | 1 |

Both smoke tests accepted 43 rows and rejected 7. OCR completed 38 cases, recorded 5 unreadable scans, and left 0 pending. Case `APPL-2026-0001` passed both review stages and was exported. The tests matched the CSV SHA-256 to the receipt, verified that exporting again without new approvals returned HTTP `204`, and printed `PASS: upload, OCR, both reviews, export, and delivery`.

### Backup retention

The retention check created eight backups while the isolated Compose deployment was running. The filenames use UTC timestamps.

Before the eighth backup:

```text
mongo-20261128T024226572885Z.archive.gz
mongo-20261128T024226744821Z.archive.gz
mongo-20261128T024226888908Z.archive.gz
mongo-20261128T024227033272Z.archive.gz
mongo-20261128T024227183235Z.archive.gz
mongo-20261128T024227324764Z.archive.gz
mongo-20261128T024227468658Z.archive.gz
```

After the eighth backup:

```text
mongo-20261128T024226744821Z.archive.gz
mongo-20261128T024226888908Z.archive.gz
mongo-20261128T024227033272Z.archive.gz
mongo-20261128T024227183235Z.archive.gz
mongo-20261128T024227324764Z.archive.gz
mongo-20261128T024227468658Z.archive.gz
mongo-20261128T024227622363Z.archive.gz
```

The eighth backup replaced the oldest archive, leaving seven files. The newest archive was restored into a separate database. `mongorestore` reported 2 documents restored and 0 failures. The source and restored databases each contained 2 batches, with 43 cases in the restored `sample-batch`. Comparing every document in the `batches` collection returned `allBatchDocumentsMatch: true`.

## 4. AI-generated code requiring further review

None

## 5. Incomplete work and next steps

The required Q1–Q3 functionality is implemented and passed local acceptance checks. The checks covered CSV import and review, OCR retries and interruption recovery, idempotent delivery, Compose startup, readiness, and backup restoration. These runs found no failures that blocked the main workflow.

With one additional day, I would add a concurrent export test. I would submit two export requests for the same batch while the first delivery response is delayed, then verify that each case belongs to one export, the account-opening mock ingests the file once, and the database stores the matching receipt.
