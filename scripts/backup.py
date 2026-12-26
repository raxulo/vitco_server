"""
Back up the PostgreSQL database the app uses (DATABASE_URL from .env / environment).

    python scripts/backup.py                          dump to storage/backups/
    python scripts/backup.py --docker vitco-pg18      use pg_dump inside a Postgres container
    python scripts/backup.py --out /root/backups --keep 7

The dump is pg_dump's custom format (-Fc): compressed, restorable table by table.
Restore it with:
    pg_restore -U <user> -h <host> -d <database> --clean --if-exists <file>.dump
(with --docker:  docker exec -i <container> pg_restore -U <user> -d <database> --clean --if-exists < <file>.dump)

The password never appears on a command line or in the output: pg_dump gets it from
the PGPASSWORD environment variable.

Python 3.13+
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy.engine import make_url  # noqa: E402

from app.config.settings import settings  # noqa: E402
from app.core.clock import now_naive_ist  # noqa: E402

DEFAULT_OUT = ROOT / "storage" / "backups"
PREFIX = "pg_"


def _target() -> tuple[str, int, str, str, str | None]:
    url = make_url(settings.DATABASE_URL)
    if not url.drivername.startswith("postgresql"):
        raise SystemExit(f"DATABASE_URL is not PostgreSQL ({url.drivername}); nothing to back up with pg_dump.")
    return url.host or "localhost", url.port or 5432, url.database or "postgres", url.username or "postgres", url.password


def _prune(out_dir: Path, database: str, keep: int) -> list[Path]:
    dumps = sorted(out_dir.glob(f"{PREFIX}{database}_*.dump"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = dumps[keep:]
    for path in removed:
        path.unlink()
    return removed


def backup(out_dir: Path, container: str | None, keep: int | None) -> Path:
    host, port, database, user, password = _target()
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{PREFIX}{database}_{now_naive_ist():%Y%m%d_%H%M%S}.dump"
    partial = target.with_suffix(".dump.part")

    env = os.environ.copy()
    if password:
        env["PGPASSWORD"] = password

    if container:
        # Inside the container the server is local; only the password is passed in (by name, not value).
        command = ["docker", "exec", *(["-e", "PGPASSWORD"] if password else []), container,
                   "pg_dump", "-U", user, "-d", database, "-Fc"]
        where = f"container {container}, database {database}"
    else:
        if shutil.which("pg_dump") is None:
            raise SystemExit("pg_dump not found. Install the PostgreSQL client tools, or use --docker <container>.")
        command = ["pg_dump", "-h", host, "-p", str(port), "-U", user, "-d", database, "-Fc", "--no-password"]
        where = f"{host}:{port}, database {database}"

    print(f"Backing up {where} -> {target}")
    with partial.open("wb") as handle:
        result = subprocess.run(command, stdout=handle, stderr=subprocess.PIPE, env=env)
    if result.returncode != 0 or partial.stat().st_size == 0:
        partial.unlink(missing_ok=True)
        raise SystemExit(f"Backup FAILED (exit {result.returncode}): {result.stderr.decode(errors='replace').strip()}")
    partial.replace(target)

    size_mb = target.stat().st_size / (1024 * 1024)
    print(f"OK: {target.name} ({size_mb:.2f} MB)")
    if keep:
        for path in _prune(out_dir, database, keep):
            print(f"Removed old backup {path.name}")
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up the app's PostgreSQL database with pg_dump.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"folder for the dump (default {DEFAULT_OUT})")
    parser.add_argument("--docker", metavar="CONTAINER", help="run pg_dump inside this Postgres container")
    parser.add_argument("--keep", type=int, default=None, help="keep only the newest N backups of this database")
    arguments = parser.parse_args()
    if arguments.keep is not None and arguments.keep < 1:
        raise SystemExit("--keep must be 1 or more")
    backup(arguments.out, arguments.docker, arguments.keep)


if __name__ == "__main__":
    main()
