# Operations runbook

Run deployment commands from `q3_deploy/` unless a step specifies another directory.

## Start the system

1. Copy `.env.example` to `.env` and set the following values. On a clean checkout, `cp .env.example .env` supplies these defaults. Keep `.env` out of Git.

   ```dotenv
   MONGO_URL=mongodb://mongo:27017
   MONGO_DB=identity_verification
   OCR_URL=http://mock_ocr:9100/ocr/parse
   ONBOARDING_URL=http://mock_onboarding:9200/ingest
   SEED_CSV_PATH=/srv/data/account_applications.csv
   ```

2. Run `docker compose up --build`.

3. Check readiness in a second terminal with `curl -i http://127.0.0.1:8080/api/ready`.

   Expected result: HTTP 200 and `{"ready":true}` once MongoDB is reachable. `/api/health` checks API liveness.

4. Run `bash scripts/smoke_test.sh` in another terminal.

   Expected result: the script prints the export ID, the delivery receipt and `PASS: upload, OCR, both reviews, export, and delivery`. The verified run returned receipt `DLV-0001`.

   nginx forwards `/api/*` to the API and preserves `/ocr/parse` for OCR. Its `9m` request limit leaves room for multipart headers around an 8 MiB CSV. The API read timeout of `30s` allows delivery retries. The direct OCR read timeout of `10s` cuts off a stalled response before the mock’s configured 20-second delay.

## Read logs

Run `docker compose logs --tail=100 api mock_ocr mock_onboarding nginx` to inspect recent service logs. Add `-f` to follow new output.

- **Database:** Run `docker compose logs --tail=100 mongo`.
- **Case:** Match the internal case `id` to `case_id` in the OCR service’s `GET /debug/requests` and check `outcome`.
- **Export:** Match `export_id` to `idempotency_key` in the onboarding service’s `GET /debug/deliveries` and check `delivery_id` and `attempts`.

## Diagnose OCR failures

1. Run the following check from the API container.

   ```bash
   docker compose exec -T api python -c \
     "from urllib.request import urlopen; print(urlopen('http://mock_ocr:9100/online', timeout=3).read().decode())"
   ```

   Expected response: `{"online": true}`.

2. Inspect `docker compose logs --tail=100 mock_ocr api` and the `ocr_failure_reason` for each failed case. Set `BATCH_ID` to the ID returned at upload, then run the following command.

   ```bash
   curl -fsS "http://127.0.0.1:8080/api/batches/$BATCH_ID/cases?status=ocr_failed&page_size=100"
   ```

3. Use `docker compose restart mock_ocr` when the OCR service is unavailable. Capture any needed OCR debug records first because the mock clears them on restart. Repeat the online check.

   Use the recorded case status to choose the next action for timeouts or exhausted retries.

   - `pending` after interruption: once OCR is online, run `curl -i -X POST "http://127.0.0.1:8080/api/batches/$BATCH_ID/process"` to resume the batch.
   - `ocr_failed` after retries are exhausted: once OCR is online, upload the affected rows as a new batch and process it.

   An unreadable scan requires a corrected image before processing again.

## Restore a backup

1. Select a `mongo-*.archive.gz` file from `backups/` or the configured `BACKUP_DIR`, set `ARCHIVE` to its path, and run `docker compose stop api` to pause application writes. To create a backup while the system is running, use `bash scripts/backup.sh`. It prints the archive path and retains the newest seven files.

2. Run the following commands to restore the archive into a new database.

   ```bash
   RESTORE_DB="identity_restore_$(date +%Y%m%d%H%M%S)"
   docker compose exec -T mongo mongorestore --archive --gzip \
     --nsInclude='identity_verification.*' \
     --nsFrom='identity_verification.*' \
     --nsTo="$RESTORE_DB.*" < "$ARCHIVE"
   ```

3. Run `docker compose start api`, then check API readiness and query the restored database in the same terminal.

   ```bash
   curl -i http://127.0.0.1:8080/api/ready

   docker compose exec -T mongo mongosh "$RESTORE_DB" --quiet --eval '
     const seed = db.batches.findOne({_id: "sample-batch"});
     printjson({restoredCount: db.batches.countDocuments({}), seedCases: seed.cases.length});
   '
   ```

   Expected result: the API returns HTTP 200 on its configured database. In the verified restore, the source and restored databases each held two batches, and the restored seed batch contained 43 cases.
