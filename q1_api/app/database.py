from collections import Counter
from datetime import datetime, timezone
from uuid import uuid4

from bson import BSON
from pymongo.collection import Collection

from .workflow import REQUIRED_PREVIOUS_STATUS, Status


# Keep headroom below MongoDB's 16 MiB document limit for later case updates.
MAX_INITIAL_BATCH_BYTES = 8 * 1024 * 1024


class BatchTooLarge(Exception):
    pass


class RecordNotFound(Exception):
    pass


class InvalidTransition(Exception):
    pass


def summarize_batch(batch: dict) -> dict:
    """Build the public batch response from the stored document."""
    counts = Counter(case["status"] for case in batch["cases"])

    return {
        "batch_id": batch["_id"],
        "filename": batch["filename"],
        "created_at": batch["created_at"],
        "accepted": len(batch["cases"]),
        "rejected": len(batch["rejections"]),
        "rejections": batch["rejections"],
        # Include zero counts so callers can always read the same keys.
        "counts": {
            status.value: counts[status.value]
            for status in Status
        },
    }


def create_batch(
    collection: Collection,
    filename: str,
    accepted: list[dict],
    rejected: list[dict],
    *,
    batch_id: str | None = None,
) -> dict:
    """Insert the complete batch in a single MongoDB write."""
    cases = []

    for row in accepted:
        cases.append({
            **row,
            "id": uuid4().hex,
            "status": Status.PENDING.value,
        })

    batch = {
        "_id": batch_id if batch_id is not None else uuid4().hex,
        "filename": filename,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "cases": cases,
        "rejections": rejected,
    }

    if len(BSON.encode(batch)) > MAX_INITIAL_BATCH_BYTES:
        raise BatchTooLarge("Batch is too large; split the CSV into smaller files")

    collection.insert_one(batch)
    return summarize_batch(batch)


def find_batch(collection: Collection, batch_id: str) -> dict:
    batch = collection.find_one({"_id": batch_id})

    if batch is None:
        raise RecordNotFound("Batch not found")

    return batch


def list_cases(
    collection: Collection,
    batch_id: str,
    status: Status | None,
    page: int,
    page_size: int,
) -> dict:
    batch = find_batch(collection, batch_id)
    cases = batch["cases"]

    if status is not None:
        cases = [
            case for case in cases
            if case["status"] == status.value
        ]

    # Filtering must happen before calculating the total and slicing the page.
    start = (page - 1) * page_size
    end = start + page_size

    return {
        "page": page,
        "page_size": page_size,
        "total": len(cases),
        "items": cases[start:end],
    }


def transition_case(
    collection: Collection,
    case_id: str,
    target: Status,
    *,
    ocr_fields: dict | None = None,
    ocr_failure_reason: str | None = None,
) -> dict:
    expected = REQUIRED_PREVIOUS_STATUS[target]

    updates = {"cases.$.status": target.value}

    if ocr_fields is not None:
        updates["cases.$.ocr_fields"] = ocr_fields

    if ocr_failure_reason is not None:
        updates["cases.$.ocr_failure_reason"] = ocr_failure_reason

    # Store the OCR result and the new status in the same database write.
    result = collection.update_one(
        {
            "cases": {
                "$elemMatch": {
                    "id": case_id,
                    "status": expected.value,
                }
            }
        },
        {"$set": updates},
    )

    if result.matched_count == 1:
        return {"id": case_id, "status": target.value}


    batch = collection.find_one(
        {"cases.id": case_id},
        {"cases.$": 1},
    )

    if batch is None:
        raise RecordNotFound("Case not found")

    current = batch["cases"][0]["status"]
    raise InvalidTransition(
        f"Cannot change case from {current} to {target.value}; "
        f"required current status is {expected.value}"
    )