"""Create a MongoDB archive using an operator-managed Database Tools config."""
from __future__ import annotations

import argparse
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("backups/edge"))
    parser.add_argument("--config", type=Path, required=True, help="Protected mongodump YAML connection config")
    parser.add_argument("--database", default="attendance_db")
    args = parser.parse_args()
    if not args.config.is_file():
        parser.error("The MongoDB connection config does not exist.")
    mongodump = shutil.which("mongodump")
    if not mongodump:
        parser.error("Install the MongoDB Database Tools and put mongodump on PATH.")
    args.output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive = args.output / f"attendance_{stamp}_{uuid4().hex[:8]}.archive.gz"
    partial = archive.with_suffix(".partial")
    try:
        subprocess.run([
            mongodump, "--config", str(args.config), "--db", args.database,
            "--gzip", f"--archive={partial}",
        ], check=True)
        partial.rename(archive)
    finally:
        partial.unlink(missing_ok=True)
    print(f"Created MongoDB backup {archive}")


if __name__ == "__main__":
    main()
