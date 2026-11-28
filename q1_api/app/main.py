"""Securities account identity verification: API entry point.

Keep the ASGI entry point importable as `app.main:app` from q1_api/.
Organize application modules within this package. The repository README
defines fixed paths and names in section 2.
"""

import io
import os
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from pathlib import Path

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.errors import ConnectionFailure, DuplicateKeyError

from . import database, exports, integrations, processing
from .validation import parse_applications_csv
from .workflow import REVIEW_RESULT, Status


MAX_UPLOAD_BYTES = 8 * 1024 * 1024

def seed_sample(collection: Collection, source: str) -> None:
    seed_id = "sample-batch"

    if collection.find_one({"_id": seed_id}, {"_id": 1}) is not None:
        return

    path = Path(source)
    with path.open(encoding="utf-8-sig", newline="") as csv_file:
        accepted, rejected = parse_applications_csv(csv_file)

    try:
        database.create_batch(
            collection,
            path.name,
            accepted,
            rejected,
            batch_id=seed_id,
        )
    except DuplicateKeyError:
        # Another process may have inserted the same seed during startup.
        if collection.find_one({"_id": seed_id}, {"_id": 1}) is None:
            raise

@asynccontextmanager
async def lifespan(app: FastAPI):
    mongo_url = os.getenv("MONGO_URL", "mongodb://127.0.0.1:27017")
    database_name = os.getenv("MONGO_DB", "identity_verification")

    with MongoClient(mongo_url, serverSelectionTimeoutMS=3000) as client:
        collection = client[database_name]["batches"]
        app.state.batches = collection

        seed_path = os.getenv("SEED_CSV_PATH")
        if seed_path:
            seed_sample(collection, seed_path)

        yield


app = FastAPI(
    title="Securities Account Identity Verification",
    lifespan=lifespan,
)


def get_collection(request: Request) -> Collection:
    return request.app.state.batches


Batches = Annotated[Collection, Depends(get_collection)]


class ReviewRequest(BaseModel):
    stage: Annotated[int, Field(strict=True, ge=1, le=2)]
    decision: Literal["approve", "reject"]


@app.exception_handler(database.RecordNotFound)
async def handle_not_found(request: Request, error: database.RecordNotFound):
    return JSONResponse(status_code=404, content={"detail": str(error)})


@app.exception_handler(database.InvalidTransition)
async def handle_conflict(request: Request, error: database.InvalidTransition):
    return JSONResponse(status_code=409, content={"detail": str(error)})


@app.exception_handler(database.BatchTooLarge)
async def handle_large_batch(request: Request, error: database.BatchTooLarge):
    return JSONResponse(status_code=413, content={"detail": str(error)})


@app.exception_handler(ConnectionFailure)
async def handle_database_failure(request: Request, error: ConnectionFailure):
    return JSONResponse(
        status_code=503,
        content={"detail": "Database unavailable"},
    )


@app.exception_handler(integrations.RemoteFailure)
async def handle_remote_failure(
    request: Request,
    error: integrations.RemoteFailure,
):
    return JSONResponse(status_code=503, content={"detail": str(error)})


@app.get("/api/health")
def health():
    return {"status": "ok"}

@app.get("/api/ready")
def readiness(collection: Batches):
    collection.database.command("ping")
    return {"ready": True}


@app.post("/api/batches", status_code=201)
def import_batch(file: UploadFile, collection: Batches):
    # Read one extra byte so a file exactly at the size limit is accepted.
    raw = file.file.read(MAX_UPLOAD_BYTES + 1)

    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Upload exceeds 8 MiB; split the CSV")

    try:
        # Accept UTF-8 files with or without a byte order mark.
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise HTTPException(422, "CSV must use UTF-8 encoding") from error

    try:
        accepted, rejected = parse_applications_csv(
            io.StringIO(text, newline="")
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

    return database.create_batch(
        collection,
        file.filename or "applications.csv",
        accepted,
        rejected,
    )


@app.get("/api/batches/{batch_id}")
def get_batch(batch_id: str, collection: Batches):
    batch = database.find_batch(collection, batch_id)
    return database.summarize_batch(batch)


@app.get("/api/batches/{batch_id}/cases")
def get_cases(
    batch_id: str,
    collection: Batches,
    status: Status | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    return database.list_cases(collection, batch_id, status, page, page_size)


@app.post("/api/cases/{case_id}/review")
def review_case(case_id: str, review: ReviewRequest, collection: Batches):
    target = REVIEW_RESULT[(review.stage, review.decision)]
    return database.transition_case(collection, case_id, target)


@app.post("/api/batches/{batch_id}/process", status_code=202)
def start_processing(
    batch_id: str,
    background_tasks: BackgroundTasks,
    collection: Batches,
):
    batch = database.find_batch(collection, batch_id)

    if any(case["status"] == Status.PENDING.value for case in batch["cases"]):
        # Pass the function itself so FastAPI runs it after sending the response.
        background_tasks.add_task(
            processing.process_batch,
            collection,
            batch_id,
        )

    return database.summarize_batch(batch)


@app.post("/api/batches/{batch_id}/export")
def export_cases(batch_id: str, collection: Batches):
    result = exports.export_batch(collection, batch_id)

    if result is None:
        return Response(status_code=204)

    return result