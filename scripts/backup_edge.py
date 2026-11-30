"""Create an edge backup without copying secret values.

Usage: python scripts/backup_edge.py --output backups/edge
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path


SECRET_KEYS = {"password", "token", "secret", "key", "embedding_key"}


def public_environment() -> dict[str, str]:
    result = {}
    for name, value in os.environ.items():
        if any(secret in name.lower() for secret in SECRET_KEYS):
            continue
        if name.startswith(("DB_", "REDIS_", "CLOUD_", "APP_", "ENVIRONMENT", "LOG_")):
            result[name] = value
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="backups/edge")
    parser.add_argument("--container", default="attendance_postgres")
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dump_path = output / f"attendance_{stamp}.sql"
    config_path = output / f"config_{stamp}.json"
    with config_path.open("w", encoding="utf-8") as file:
        json.dump({"created_at": stamp, "environment": public_environment()}, file, indent=2)
    command = ["docker", "exec", args.container, "pg_dump", "-U", os.getenv("DB_USER", "postgres"), os.getenv("DB_NAME", "attendance_db")]
    with dump_path.open("wb") as file:
        subprocess.run(command, check=True, stdout=file)
    print(f"Created database backup: {dump_path}")
    print(f"Created non-secret configuration backup: {config_path}")


if __name__ == "__main__":
    main()
