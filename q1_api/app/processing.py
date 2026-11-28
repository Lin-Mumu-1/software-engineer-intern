import logging
from threading import Lock

from pymongo.collection import Collection

from . import database, integrations
from .workflow import Status


logger = logging.getLogger(__name__)

_active_batches: set[str] = set()
_active_lock = Lock()


def process_batch(collection: Collection, batch_id: str) -> None:
    # Avoid doing the same batch twice in this application process.
    with _active_lock:
        if batch_id in _active_batches:
            return
        _active_batches.add(batch_id)

    try:
        batch = database.find_batch(collection, batch_id)

        with integrations.new_client() as client:
            for case in batch["cases"]:
                if case["status"] != Status.PENDING.value:
                    continue

                try:
                    fields = integrations.parse_image(client, case)
                except integrations.RemoteFailure as error:
                    target = Status.OCR_FAILED
                    result = {"ocr_failure_reason": str(error)}
                else:
                    target = Status.OCR_DONE
                    result = {"ocr_fields": fields}

                try:
                    database.transition_case(
                        collection,
                        case["id"],
                        target,
                        **result,
                    )
                except database.InvalidTransition:
                    # Another worker may have already finished this case.
                    continue

    except Exception:
        # The unfinished cases remain pending and can be processed again.
        logger.exception("OCR worker stopped for batch %s", batch_id)
        raise
    finally:
        with _active_lock:
            _active_batches.discard(batch_id)