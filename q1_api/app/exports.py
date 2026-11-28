import csv
import io
from uuid import uuid4

from pymongo import ReturnDocument
from pymongo.collection import Collection

from . import database, integrations
from .workflow import REQUIRED_PREVIOUS_STATUS, Status


CSV_COLUMNS = (
    "case_ref",
    "applicant_name",
    "id_number",
    "dob",
    "issue_date",
    "image_ref",
    "ocr_full_name",
    "ocr_id_number",
    "ocr_dob",
    "ocr_issue_date",
    "ocr_confidence",
)


def reserve_export(collection: Collection, batch_id: str) -> tuple[dict, str | None]:
    export_id = uuid4().hex
    eligible = REQUIRED_PREVIOUS_STATUS[Status.EXPORTED].value

    # Reserve every currently eligible case and persist the export identity
    # in the same atomic update of the batch document.
    batch = collection.find_one_and_update(
        {
            "_id": batch_id,
            "cases.status": eligible,
        },
        {
            "$set": {
                "cases.$[approved].status": Status.EXPORTED.value,
                "cases.$[approved].export_id": export_id,
            },
            "$push": {
                "exports": {
                    "id": export_id,
                    "filename": f"export-{export_id}.csv",
                    "receipt": None,
                }
            },
        },
        array_filters=[{"approved.status": eligible}],
        return_document=ReturnDocument.AFTER,
    )

    if batch is not None:
        return batch, export_id

    # Even with no new approvals, an older export may still need delivery.
    return database.find_batch(collection, batch_id), None


def build_csv(batch: dict, export_id: str) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)

    for case in batch["cases"]:
        if case.get("export_id") != export_id:
            continue

        fields = case.get("ocr_fields", {})
        writer.writerow(
            [
                case["case_ref"],
                case["applicant_name"],
                case["id_number"],
                case["dob"],
                case["issue_date"],
                case["image_ref"],
                fields.get("full_name", ""),
                fields.get("id_number", ""),
                fields.get("dob", ""),
                fields.get("issue_date", ""),
                fields.get("confidence", ""),
            ]
        )

    return output.getvalue().encode("utf-8")


def export_batch(collection: Collection, batch_id: str) -> dict | None:
    batch, new_export_id = reserve_export(collection, batch_id)
    outstanding = [
        item for item in batch.get("exports", [])
        if item["receipt"] is None
    ]

    if not outstanding:
        return None

    result = None

    with integrations.new_client() as client:
        for item in outstanding:
            export_id = item["id"]
            content = build_csv(batch, export_id)
            receipt = integrations.deliver_csv(
                client,
                export_id,
                item["filename"],
                content,
            )

            # Keep the first receipt recorded locally if two requests overlap.
            collection.update_one(
                {
                    "_id": batch_id,
                    "exports": {
                        "$elemMatch": {"id": export_id, "receipt": None}
                    },
                },
                {"$set": {"exports.$.receipt": receipt}},
            )

            if export_id == new_export_id or new_export_id is None:
                result = {
                    "export_id": export_id,
                    "filename": item["filename"],
                    "receipt": receipt,
                    "csv": content.decode("utf-8"),
                }

    return result