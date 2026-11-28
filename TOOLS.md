# Tool usage record

Complete the table before submission. Include AI assistants, search engines, documentation sources, and open-source code that influenced the implementation. Replace the example rows and add rows as needed.

| Tool or source | Use | Files materially influenced |
|---|---|---|
| OpenAI Codex | Helped diagnose a pytest import error and provided examples for background tasks, retry behavior, idempotent delivery, and deployment configuration. Also helped rerun acceptance checks and prepare the runbook. | `q1_api/pytest.ini`, `q1_api/app/processing.py`, `q1_api/app/integrations.py`, `q1_api/app/exports.py`, `q3_deploy/docker-compose.yml`, and `q3_deploy/RUNBOOK.md`. See the corresponding entries in `AI_LOG.md` for further file-level details. |
| FastAPI (open-source library) | Used `UploadFile` for CSV uploads, `BackgroundTasks` to start OCR after sending the response, and `TestClient` to verify endpoints and status codes. | `q1_api/app/main.py`, `q1_api/tests/test_app.py` |
| HTTPX (open-source library) | Used `Client` to call both mocks with explicit timeouts and `MockTransport` to test transient failures, retries, and receipt handling. | `q1_api/app/integrations.py`, `q1_api/tests/test_app.py` |

Record AI interactions that influenced design or generated code in [AI_LOG.md](AI_LOG.md).
