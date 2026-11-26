"""Initialize the demo database and extend a deterministic two-week schedule."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

APPLICATION_ID = 0x56434C4E  # VCLN in the SQLite file header.
SCHEMA_VERSION = 1
MIGRATION = Path(__file__).with_name("migrations") / "001_initial.sql"
CLINIC_TIME = timezone(timedelta(hours=5, minutes=30), "IST")
HORIZON_DAYS = 14
BUSY_SECONDS = 5
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
# Fixed daily starts in clinic time. Sundays have no consulting hours.
ROSTER = (
    ("asha-rao", "Dr Asha Rao", "Cardiology", (540, 570, 840, 870)),
    ("dev-shah", "Dr Dev Shah", "Dermatology", (600, 630, 900, 930)),
    ("meera-iyer", "Dr Meera Iyer", "General Medicine", (540, 570, 780, 810)),
    ("ravi-sen", "Dr Ravi Sen", "General Medicine", (660, 690, 960, 990)),
)


@dataclass(frozen=True)
class SeedResult:
    start_date: str
    end_date: str
    doctors_in_roster: int
    slots_in_window: int
    slots_added: int
    schema_version: int


def parse_anchor(value: str) -> date:
    """Read the clinic clock once when the caller requests a relative window."""
    if value == "today":
        return datetime.now(CLINIC_TIME).date()
    try:
        anchor = date.fromisoformat(value)
        if anchor.isoformat() != value:
            raise ValueError("expected canonical calendar date")
        validate_anchor(anchor)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("use today or YYYY-MM-DD within the seed range") from exc
    return anchor


def validate_anchor(anchor: date) -> None:
    if not date(1970, 1, 1) <= anchor <= date.max - timedelta(days=HORIZON_DAYS - 1):
        raise ValueError("start date falls outside the supported schedule range")


def iter_slots(anchor: date) -> Iterator[tuple[str, int]]:
    for offset in range(HORIZON_DAYS):
        day = anchor + timedelta(days=offset)
        if day.weekday() == 6:
            continue
        midnight = datetime(day.year, day.month, day.day, tzinfo=CLINIC_TIME)
        for doctor_id, _, _, starts in ROSTER:
            for minute in starts:
                # Integer arithmetic also works near the calendar limits on Windows.
                utc_offset = midnight + timedelta(minutes=minute) - EPOCH
                yield doctor_id, utc_offset.days * 86400 + utc_offset.seconds


def database_version(conn: sqlite3.Connection) -> int:
    app_id, version, objects = conn.execute(
        "SELECT application_id, user_version, "
        "EXISTS(SELECT 1 FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*') "
        "FROM pragma_application_id, pragma_user_version"
    ).fetchone()
    if (app_id, version) == (APPLICATION_ID, SCHEMA_VERSION):
        return version
    if (app_id, version, objects) == (0, 0, 0):
        return 0
    raise ValueError("database belongs to another application or has an unsupported schema")


def configure_journal(conn: sqlite3.Connection) -> None:
    # Simultaneous first opens can contend while SQLite changes the journal mode.
    deadline = time.monotonic() + BUSY_SECONDS
    while True:
        try:
            mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            break
        except sqlite3.OperationalError as exc:
            is_busy = (getattr(exc, "sqlite_errorcode", 0) & 255) == sqlite3.SQLITE_BUSY
            if not is_busy or time.monotonic() >= deadline:
                raise
            time.sleep(0.05)
    if mode != "wal":
        raise RuntimeError("WAL requires a writable database on a local disk")
    conn.execute("PRAGMA synchronous=FULL")


def apply_schema(conn: sqlite3.Connection) -> None:
    # executescript() can end an existing transaction. Keep DDL, header and seed atomic.
    pending = ""
    for line in MIGRATION.read_text(encoding="utf-8").splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            conn.execute(pending)
            pending = ""
    if pending.strip():
        raise ValueError("incomplete SQL in migration")
    conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


def seed_database(path: Path, anchor: date) -> SeedResult:
    """Create a new clinic or extend its schedule without changing existing bookings."""
    validate_anchor(anchor)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = tuple(iter_slots(anchor))
    with closing(sqlite3.connect(path, isolation_level=None, timeout=BUSY_SECONDS)) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        database_version(conn)  # Reject unrelated databases before changing their journal mode.
        configure_journal(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            if database_version(conn) == 0:
                apply_schema(conn)
            for doctor_id, name, specialty, _ in ROSTER:
                conn.execute(
                    "INSERT INTO doctors(id, name, specialty) VALUES (?, ?, ?) "
                    "ON CONFLICT(id) DO NOTHING", (doctor_id, name, specialty),
                )
                existing = conn.execute(
                    "SELECT name, specialty FROM doctors WHERE id=?", (doctor_id,),
                ).fetchone()
                if existing != (name, specialty):
                    raise ValueError(f"seed roster differs from stored doctor {doctor_id}")
            inserted = conn.executemany(
                "INSERT INTO slots(doctor_id, starts_at_utc) VALUES (?, ?) "
                "ON CONFLICT(doctor_id, starts_at_utc) DO NOTHING", rows,
            )
            added = inserted.rowcount
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    last = anchor + timedelta(days=HORIZON_DAYS - 1)
    return SeedResult(anchor.isoformat(), last.isoformat(), len(ROSTER), len(rows), added, SCHEMA_VERSION)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="SQLite file on a local writable disk")
    parser.add_argument("--start-date", type=parse_anchor, required=True, help="YYYY-MM-DD or today (IST)")
    args = parser.parse_args(argv)
    try:
        result = seed_database(args.db, args.start_date)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
        print(f"clinic initialization failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(asdict(result), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
