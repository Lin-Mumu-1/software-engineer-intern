from enum import Enum


class Status(str, Enum):
    PENDING = "pending"
    OCR_DONE = "ocr_done"
    OCR_FAILED = "ocr_failed"
    STAGE1_APPROVED = "stage1_approved"
    STAGE1_REJECTED = "stage1_rejected"
    STAGE2_APPROVED = "stage2_approved"
    STAGE2_REJECTED = "stage2_rejected"
    EXPORTED = "exported"


# Each destination has exactly one permitted predecessor in this exercise.
REQUIRED_PREVIOUS_STATUS = {
    Status.OCR_DONE: Status.PENDING,
    Status.OCR_FAILED: Status.PENDING,
    Status.STAGE1_APPROVED: Status.OCR_DONE,
    Status.STAGE1_REJECTED: Status.OCR_DONE,
    Status.STAGE2_APPROVED: Status.STAGE1_APPROVED,
    Status.STAGE2_REJECTED: Status.STAGE1_APPROVED,
    Status.EXPORTED: Status.STAGE2_APPROVED,
}


# Translate the staff member's decision into a case status.
REVIEW_RESULT = {
    (1, "approve"): Status.STAGE1_APPROVED,
    (1, "reject"): Status.STAGE1_REJECTED,
    (2, "approve"): Status.STAGE2_APPROVED,
    (2, "reject"): Status.STAGE2_REJECTED,
}