import os
import time
from collections.abc import Callable

import httpx


class RemoteFailure(Exception):
    """An external service could not complete the requested operation."""


def new_client() -> httpx.Client:
    return httpx.Client(trust_env=False)


def request_with_retry(
    send: Callable[[], httpx.Response],
    service: str,
) -> httpx.Response:
    max_attempts = max(1, int(os.getenv("REMOTE_MAX_ATTEMPTS", "3")))
    initial_delay = max(0.0, float(os.getenv("RETRY_BACKOFF_SECONDS", "0.25")))

    for attempt in range(1, max_attempts + 1):
        try:
            response = send()
        except httpx.TransportError as error:
            # A timeout does not tell us whether the remote service acted.
            last_error = f"{type(error).__name__}: {error}"
        else:
            if 200 <= response.status_code < 300:
                return response

            last_error = f"HTTP {response.status_code}: {response.text}"

            # An unreadable scan or an invalid request will not improve on retry.
            if response.status_code < 500:
                raise RemoteFailure(f"{service}: {last_error}")

        if attempt < max_attempts:
            time.sleep(initial_delay * 2 ** (attempt - 1))

    raise RemoteFailure(
        f"{service} failed after {max_attempts} attempts: {last_error}"
    )


def parse_image(client: httpx.Client, case: dict) -> dict:
    url = os.getenv("OCR_URL", "http://127.0.0.1:9100/ocr/parse")
    timeout = float(os.getenv("OCR_TIMEOUT_SECONDS", "2"))

    response = request_with_retry(
        lambda: client.post(
            url,
            json={"case_id": case["id"], "image_ref": case["image_ref"]},
            timeout=timeout,
        ),
        "OCR",
    )

    required = {"id_number", "full_name", "dob", "issue_date", "confidence"}
    try:
        fields = response.json()
    except ValueError as error:
        raise RemoteFailure("OCR returned invalid JSON") from error

    if not isinstance(fields, dict) or not required.issubset(fields):
        raise RemoteFailure("OCR response is missing required fields")

    return {name: fields[name] for name in sorted(required)}


def deliver_csv(
    client: httpx.Client,
    export_id: str,
    filename: str,
    content: bytes,
) -> dict:
    url = os.getenv("ONBOARDING_URL", "http://127.0.0.1:9200/ingest")
    timeout = float(os.getenv("ONBOARDING_TIMEOUT_SECONDS", "2"))

    # All attempts for one export send the same bytes with the same key.
    response = request_with_retry(
        lambda: client.post(
            url,
            content=content,
            headers={
                "Content-Type": "text/csv; charset=utf-8",
                "Idempotency-Key": export_id,
                "X-File-Name": filename,
            },
            timeout=timeout,
        ),
        "Account opening",
    )

    try:
        receipt = response.json()
    except ValueError as error:
        raise RemoteFailure("Account opening returned invalid JSON") from error

    if (
        not isinstance(receipt, dict)
        or not receipt.get("delivery_id")
        or receipt.get("idempotency_key") != export_id
    ):
        raise RemoteFailure("Account opening returned an invalid receipt")

    return receipt