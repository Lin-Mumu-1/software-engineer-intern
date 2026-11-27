import csv
from datetime import date
from typing import TextIO

REQUIRED_COLUMNS = (
    "case_ref",
    "applicant_name",
    "id_number",
    "dob",
    "issue_date",
    "image_ref",
)


def is_valid_date(value: str) -> bool:
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return False
 
    return parsed.isoformat() == value


def validate_row(row: dict[str, str], accepted_refs: set[str]) -> list[str]:
    errors = []

    for column in REQUIRED_COLUMNS:
        if not row[column]:
            errors.append(f"{column} is required")

    for column in ("dob", "issue_date"):
        value = row[column]
        # Empty dates already have a "required" error.
        if value and not is_valid_date(value):
            errors.append(f"{column} must be a valid date in YYYY-MM-DD format")

    # This validator enforces the synthetic ID prefix used in the sample data.
    id_number = row["id_number"]
    if id_number and not id_number.startswith("TEST-ID-"):
        errors.append("id_number must start with TEST-ID-")

    case_ref = row["case_ref"]
    if case_ref in accepted_refs:
        errors.append(f"duplicate case_ref: {case_ref}")

    return errors


def parse_applications_csv(
    csv_file: TextIO,
) -> tuple[list[dict[str, str]], list[dict[str, int | str]]]:

    reader = csv.reader(csv_file, strict=True)

    try:
        header = next(reader, None)
    except csv.Error as error:
        raise ValueError(f"Row 1: invalid CSV header: {error}") from error

    if header is None:
        raise ValueError("Row 1: CSV file is empty")

    header = [column.strip() for column in header]

    # Allow any column order, but require each expected column exactly once.
    if len(header) != len(REQUIRED_COLUMNS) or set(header) != set(REQUIRED_COLUMNS):
        expected = ", ".join(REQUIRED_COLUMNS)
        raise ValueError(f"Row 1: expected these six columns: {expected}")

    accepted = []
    rejected = []
    accepted_refs = set()

    while True:
        # Capture the starting line before reading a potentially multiline record.
        row_number = reader.line_num + 1

        try:
            values = next(reader)
        except StopIteration:
            break
        except csv.Error as error:
            raise ValueError(f"Row {row_number}: invalid CSV: {error}") from error

        # Check the column count before zip(), which would drop unmatched values.
        if len(values) != len(header):
            rejected.append({
                "row": row_number,
                "reason": f"expected {len(header)} columns, found {len(values)}",
            })
            continue

        row = {
            column: value.strip()
            for column, value in zip(header, values)
        }

        errors = validate_row(row, accepted_refs)

        if errors:
            rejected.append({
                "row": row_number,
                "reason": "; ".join(errors),
            })
            continue

        # A rejected row does not reserve its case_ref within this batch.
        accepted.append(row)
        accepted_refs.add(row["case_ref"])

    return accepted, rejected