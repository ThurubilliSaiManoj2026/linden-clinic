"""Exercise the released schema through independent on-disk SQLite connections."""

from __future__ import annotations

import argparse
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from backend.clinic import bootstrap

ANCHOR = date(2026, 11, 25)
BOOK = """
INSERT INTO appointments
    (id, slot_id, phone_digest, patient_name, booking_request_id, booked_at_utc)
VALUES (?, ?, ?, 'Demo Guest', ?, 1795500000)
"""
CANCEL = """
UPDATE appointments SET cancelled_at_utc=1795500010, cancellation_request_id=?
WHERE id=? AND phone_digest=? AND cancelled_at_utc IS NULL
"""
DIGEST = bytes(range(32))


class SchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "clinic.sqlite3"
        self.result = bootstrap.seed_database(self.db, ANCHOR)
        self.conn = self.connect()
        self.addCleanup(self.conn.close)
        self.slot = self.conn.execute("SELECT MIN(id) FROM slots").fetchone()[0]

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db, isolation_level=None, timeout=5)
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def book(self, conn: sqlite3.Connection, ref: str, slot: int | None = None) -> None:
        conn.execute(BOOK, (ref, self.slot if slot is None else slot, DIGEST, "book-" + ref))

    def count(self, query: str) -> int:
        return self.conn.execute(query).fetchone()[0]

    def test_seed_grid_clinic_time_and_integrity(self) -> None:
        self.assertEqual((self.result.doctors_in_roster, self.result.slots_added), (4, 192))
        self.assertEqual(self.count("SELECT COUNT(*) FROM available_slots"), 192)
        self.assertEqual(self.count("SELECT COUNT(*) FROM schedule_events"), 192)
        self.assertEqual(self.count("SELECT COUNT(*) FROM public_bookings"), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM slots WHERE strftime('%w', "
                                   "starts_at_utc, 'unixepoch', '+330 minutes')='0'"), 0)
        first = self.conn.execute(
            "SELECT datetime(MIN(starts_at_utc), 'unixepoch') FROM slots WHERE doctor_id='asha-rao'"
        ).fetchone()[0]
        self.assertEqual(first, "2026-11-25 03:30:00")
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        self.assertEqual(self.conn.execute("PRAGMA journal_mode").fetchone(), ("wal",))

    def test_seed_replay_and_overlapping_windows_preserve_bookings(self) -> None:
        self.book(self.conn, "A000000001")
        again = bootstrap.seed_database(self.db, ANCHOR)
        self.assertEqual(again.slots_added, 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM schedule_events"), 193)
        extended = bootstrap.seed_database(self.db, ANCHOR + timedelta(days=1))
        self.assertEqual(extended.slots_added, 16)
        self.assertEqual(self.count("SELECT COUNT(*) FROM slots"), 208)
        self.assertEqual(self.count("SELECT COUNT(*) FROM available_slots"), 207)
        self.assertEqual(self.count("SELECT COUNT(*) FROM public_bookings"), 1)

    def test_competing_bookings_commit_once(self) -> None:
        barrier = Barrier(8, timeout=10)

        def race(i: int) -> bool:
            with closing(self.connect()) as conn:
                barrier.wait()
                try:
                    self.book(conn, f"A{i:09d}")
                except sqlite3.IntegrityError as exc:
                    self.assertIn("appointments.slot_id", str(exc))
                    return False
                return True

        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(race, range(8))), 1)
        self.assertEqual(self.count("SELECT COUNT(*) FROM schedule_events WHERE kind='booked'"), 1)

    def test_scope_cancellation_and_rebooking(self) -> None:
        self.book(self.conn, "A000000001")
        self.assertEqual(self.conn.execute(CANCEL, ("cancel-1", "A000000001", bytes(32))).rowcount, 0)
        self.assertEqual(self.conn.execute(CANCEL, ("cancel-1", "A000000001", DIGEST)).rowcount, 1)
        self.assertEqual(self.conn.execute(CANCEL, ("cancel-1", "A000000001", DIGEST)).rowcount, 0)
        self.book(self.conn, "B000000001")
        kinds = self.conn.execute(
            "SELECT kind FROM schedule_events WHERE slot_id=? ORDER BY sequence", (self.slot,)
        ).fetchall()
        self.assertEqual(kinds, [("slot_added",), ("booked",), ("cancelled",), ("booked",)])
        self.assertEqual(self.count("SELECT COUNT(*) FROM appointments"), 2)

    def test_events_and_bookings_are_visible_together_after_commit(self) -> None:
        with closing(self.connect()) as reader:
            self.conn.execute("BEGIN IMMEDIATE")
            self.book(self.conn, "A000000001")
            self.assertEqual(reader.execute("SELECT COUNT(*) FROM public_bookings").fetchone(), (0,))
            self.assertEqual(reader.execute("SELECT MAX(sequence) FROM schedule_events").fetchone(), (192,))
            self.conn.rollback()
            self.assertEqual(reader.execute("SELECT MAX(sequence) FROM schedule_events").fetchone(), (192,))
            self.book(self.conn, "B000000001")
            self.assertEqual(reader.execute("SELECT COUNT(*) FROM public_bookings").fetchone(), (1,))
            self.assertEqual(reader.execute("SELECT MAX(sequence) FROM schedule_events").fetchone(), (193,))

    def test_public_projection_fields(self) -> None:
        columns = [row[1] for row in self.conn.execute("PRAGMA table_info(public_bookings)")]
        self.assertEqual(columns, ["slot_id", "doctor_id", "starts_at_utc"])
        columns = [row[1] for row in self.conn.execute("PRAGMA table_info(schedule_events)")]
        self.assertEqual(columns, ["sequence", "kind", "slot_id"])

    def test_constraints_reject_bad_references_grid_phone_replays_and_history_edits(self) -> None:
        self.book(self.conn, "A000000001")
        other = self.slot + 1
        bad = [
            (BOOK, ("B000000001", -1, DIGEST, "other")),
            (BOOK, ("B000000001", other, b"short", "other")),
            (BOOK, ("B000000001", other, DIGEST, "book-A000000001")),
            ("INSERT INTO slots(doctor_id, starts_at_utc) VALUES ('asha-rao', 1)", ()),
            ("UPDATE slots SET starts_at_utc=starts_at_utc+86400 WHERE id=?", (self.slot,)),
            ("UPDATE appointments SET patient_name='Changed'", ()),
            ("DELETE FROM appointments", ()),
            ("UPDATE appointments SET cancelled_at_utc=1795500005", ()),
            ("UPDATE appointments SET cancelled_at_utc=1, cancellation_request_id='late'", ()),
        ]
        for statement, parameters in bad:
            with self.subTest(statement=statement, parameters=parameters), self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute(statement, parameters)
        self.assertEqual(self.count("SELECT COUNT(*) FROM public_bookings"), 1)

    def test_slot_cannot_be_booked_at_or_after_start(self) -> None:
        sql = BOOK.replace("1795500000", "(SELECT starts_at_utc FROM slots WHERE id=?)")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "precede the slot"):
            self.conn.execute(sql, ("A000000001", self.slot, DIGEST, "request", self.slot))

    def test_concurrent_initializers_get_one_seed(self) -> None:
        db = self.db.with_name("race.sqlite3")
        barrier = Barrier(4, timeout=10)

        def run(_: int) -> int:
            barrier.wait()
            return bootstrap.seed_database(db, ANCHOR).slots_added

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sorted(pool.map(run, range(4))), [0, 0, 0, 192])

    def test_foreign_and_newer_database_rejected(self) -> None:
        foreign = self.db.with_name("other.sqlite3")
        with closing(sqlite3.connect(foreign)) as conn:
            conn.execute("CREATE TABLE sqlitex(x INTEGER)")
        original = foreign.read_bytes()
        with self.assertRaises(ValueError):
            bootstrap.seed_database(foreign, ANCHOR)
        self.assertEqual(foreign.read_bytes(), original)
        self.conn.execute("PRAGMA user_version=2")
        with self.assertRaises(ValueError):
            bootstrap.seed_database(self.db, ANCHOR)

    def test_failure_during_migration_rolls_back_ddl(self) -> None:
        db = self.db.with_name("failed.sqlite3")
        migration = self.db.with_suffix(".sql")
        migration.write_text("CREATE TABLE transient(x INTEGER);\nINVALID STATEMENT;\n", encoding="utf-8")
        with patch.object(bootstrap, "MIGRATION", migration), self.assertRaises(sqlite3.OperationalError):
            bootstrap.seed_database(db, ANCHOR)
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (0,))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sqlite_schema").fetchone(), (0,))
        self.assertEqual(bootstrap.seed_database(db, ANCHOR).slots_added, 192)

    def test_calendar_input_validation(self) -> None:
        for value in ("2026-02-30", "20261125", "9999-12-31", "1969-12-31", "tomorrow"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                bootstrap.parse_anchor(value)
        self.assertEqual(bootstrap.parse_anchor("2026-11-25"), ANCHOR)
