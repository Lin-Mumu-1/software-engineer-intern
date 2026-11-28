# AI interaction record

Record interactions that influenced architecture, implementation decisions, or generated code. Include prompt excerpts, conversation links, or exported records. Routine lookups do not require entries.

Complete one entry per relevant interaction using the template below. Replace bracketed prompts and add entries as needed. If AI did not materially influence the code, state that and remove the blank entry.

## Interaction 1: Q1 validation and pytest imports

| Field | Description |
|---|---|
| Tool or model | OpenAI Codex |
| Prompt or record | How should Q1 be implemented, where is the `TEST-ID-` prefix specified, and why does pytest fail to import `app` from the repository root? |
| Affected files | `q1_api/app/validation.py` (prefix validation), `q1_api/app/main.py` (upload route), `q1_api/app/workflow.py` and `q1_api/app/database.py` (review transitions), `q1_api/tests/test_app.py` and `q1_api/pytest.ini` (API tests and import path) |

### Adopted output

I chose MongoDB and checked the implementation against the import and review requirements. Codex provided examples of receiving a CSV with `UploadFile` and defining review transition rules in one place. When pytest reported `No module named 'app'` during collection, I adopted the suggested `pythonpath = .` setting.

### Changes and rejected output

I confirmed the `TEST-ID-` requirement in the exercise and kept the `app.main:app` entry point. I ran pytest from the repository root and checked that the sample produced 43 accepted rows and 7 rejected rows. I also checked the three invalid transitions that return HTTP `409`.

## Interaction 2: Background OCR and recovery

| Field | Description |
|---|---|
| Tool or model | OpenAI Codex |
| Prompt or record | How can the Q2 OCR task retry failures and resume the same batch after the worker stops? |
| Affected files | `q1_api/app/main.py` (task scheduling), `q1_api/app/processing.py` (pending cases), `q1_api/app/integrations.py` (retry settings), `q1_api/tests/test_app.py` (failure tests) |

### Adopted output

I adapted Codex's example for scheduling OCR with `BackgroundTasks`. Cases still marked `pending` in the database define what to resume after a restart. HTTPX uses a 2-second timeout and up to 3 attempts.

### Changes and rejected output

I treated HTTP `422` as a terminal scan failure for the original case, in line with the mock contract. I interrupted, restarted, and resumed a batch in the terminal, then compared the results with a clean run of the same CSV. The later rerun preserved `/debug/requests` and checked all 43 cases.

## Interaction 3: Delivery timeouts and idempotency

| Field | Description |
|---|---|
| Tool or model | OpenAI Codex |
| Prompt or record | What do `attempts: 2` and `deduplicated: true` mean when retrying the same key after a timeout returns one record from `/debug/deliveries`? |
| Affected files | `q1_api/app/exports.py` (export ID and receipt), `q1_api/app/integrations.py` (retry key), `q1_api/tests/test_app.py` (delivery failure tests) |

### Adopted output

My account-opening mock experiment showed that a CSV could be ingested before the client received a receipt. Codex helped interpret the response and provided examples of saving `export_id`, reusing it as the retry key, and recording the receipt. The tests use HTTPX `MockTransport` to simulate delivery failures.

### Changes and rejected output

I retried with the same key, checked `attempts: 2` and `deduplicated: true` in the response, and confirmed that `/debug/deliveries` contained one ingestion record for that key.

## Interaction 4: Q3 deployment, restore, and runbook

| Field | Description |
|---|---|
| Tool or model | OpenAI Codex |
| Prompt or record | How do the Compose readiness checks and backup retention work? How should I interpret the `diff` after the eighth backup and use my restore output in the runbook? |
| Affected files | `q1_api/app/main.py` and `q1_api/app/database.py` (seeding and readiness), `q3_deploy/Dockerfile`, `q3_deploy/docker-compose.yml`, `q3_deploy/.env.example`, `q3_deploy/nginx.conf` (deployment), `q3_deploy/scripts/smoke_test.sh`, `q3_deploy/scripts/backup.sh`, and `q3_deploy/RUNBOOK.md` |

### Adopted output

I used Codex's configuration and script examples for service health checks, OCR routing, and backup retention. Codex prepared the English runbook from the terminal results I had collected and the company template.

### Changes and rejected output

I ran Compose and the smoke test, checked readiness when MongoDB was stopped, compared the archive listings before and after the eighth backup, and restored an archive into a separate database. I had duplicate commands removed from the runbook and kept the template's headings and numbering.

## Interaction 5: Independent rerun of the implemented version

| Field | Description |
|---|---|
| Tool or model | OpenAI Codex |
| Prompt or record | The local mocks were stopped and their early debug records are no longer available. Can an isolated rerun of the existing version capture the OCR recovery records, delivery receipts, and backup listings? |
| Affected files | `REFLECTION.md`, `TOOLS.md`, `AI_LOG.md` |

### Adopted output

I had already run the Q1 tests, the Q2 interruption and delivery experiments, and the Q3 deployment and restore. Codex reran the existing implementation in a separate local checkout and saved the OCR request records, delivery receipts, and backup listings.

### Changes and rejected output

I used the newly captured records to supplement the evidence in `REFLECTION.md` and kept the results of the original experiments and the rerun distinguishable.
