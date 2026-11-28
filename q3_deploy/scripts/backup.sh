#!/usr/bin/env bash
# TODO Q3.3: back up the database to a timestamped file and keep only the
# 7 most recent backups. Must work while the system is running.
#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

python3 - "${BACKUP_DIR:-backups}" <<'PY'
import fcntl
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

directory = Path(sys.argv[1]).resolve()
directory.mkdir(parents=True, exist_ok=True)

with (directory / ".backup.lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = directory / f"mongo-{stamp}.archive.gz"

    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as output:
        temporary = Path(output.name)
        try:
            subprocess.run(
                [
                    "docker", "compose", "exec", "-T", "mongo",
                    "sh", "-ec",
                    'exec mongodump --db "$MONGO_DB" --archive --gzip',
                ],
                stdout=output,
                check=True,
            )
            output.flush()
            os.fsync(output.fileno())
            if output.tell() == 0:
                raise RuntimeError("mongodump produced an empty archive")
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise

    temporary.replace(target)

    archives = sorted(directory.glob("mongo-*.archive.gz"))
    for old in archives[:-7]:
        old.unlink()

    print(target)
PY
