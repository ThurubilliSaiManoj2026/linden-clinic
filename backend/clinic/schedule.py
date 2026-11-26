"""SQLite scheduling and public read models on the existing Phase 1 schema."""

from __future__ import annotations

import secrets
import sqlite3
import string
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import date as Date
from datetime import datetime, timedelta
from pathlib import Path

from .bootstrap import BUSY_SECONDS, CLINIC_TIME, HORIZON_DAYS, SCHEMA_VERSION, database_version
from .inputs import Booking, ClinicError, Result, Selector, day, doctor_key, label, local_epoch

Clock = Callable[[], float]
SLOT_FIELDS = "s.id AS slot_id, s.starts_at_utc, d.id AS doctor_id, d.name AS doctor_name, d.specialty"
SLOT_JOIN = " JOIN doctors AS d ON d.id=s.doctor_id "
APPOINTMENT_JOIN = " FROM appointments AS a JOIN slots AS s ON s.id=a.slot_id " + SLOT_JOIN


def option(row: sqlite3.Row) -> Result:
    instant = datetime.fromtimestamp(row["starts_at_utc"], CLINIC_TIME)
    return {
        "slot_id": row["slot_id"],
        "doctor_name": row["doctor_name"],
        "doctor_id": row["doctor_id"],
        "specialty": row["specialty"],
        "date": instant.date().isoformat(),
        "time_slot": instant.strftime("%H:%M"),
        "starts_at_utc": row["starts_at_utc"],
    }


def receipt(row: sqlite3.Row, status: str) -> Result:
    return {"status": status, "appointment_id": row["reference"], "slot": option(row)}


class Schedule:
    def __init__(self, path: Path, clock: Clock = time.time) -> None:
        self.uri = path.resolve().as_uri() + "?mode=rw"
        self.clock = clock

    def today(self) -> Date:
        return datetime.fromtimestamp(self.clock(), CLINIC_TIME).date()

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        try:
            with closing(
                sqlite3.connect(self.uri, uri=True, isolation_level=None, timeout=BUSY_SECONDS)
            ) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys=ON")
                conn.execute("PRAGMA synchronous=FULL")
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                try:
                    version = database_version(conn)
                except ValueError as exc:
                    raise ClinicError(
                        "database_unavailable", "The clinic database has an incompatible schema."
                    ) from exc
                if version != SCHEMA_VERSION:
                    raise ClinicError("database_unavailable", "The clinic database is not initialized.")
                yield conn
                conn.commit()
                # Connection close also rolls back any exception path, including a failed COMMIT.
        except sqlite3.Error as exc:
            code = getattr(exc, "sqlite_errorcode", 0) & 255
            if code in (sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_BUSY):
                raise ClinicError("clinic_busy", "The schedule is busy. Retry the same request.") from exc
            raise ClinicError("database_unavailable", "The clinic database is unavailable.") from exc

    @staticmethod
    def _doctor(conn: sqlite3.Connection, key: str) -> str:
        matches = [
            r["id"]
            for r in conn.execute("SELECT id,name FROM doctors")
            if doctor_key(r["name"]) == key or doctor_key(r["id"]) == key
        ]
        if len(matches) != 1:
            raise ClinicError("doctor_not_found", "Ask for the full name of a doctor in the roster.")
        return matches[0]

    def availability(self, doctor_name: str | None, specialty: str | None, date: str | None) -> Result:
        now = int(self.clock())
        today = datetime.fromtimestamp(now, CLINIC_TIME).date()
        if date is None:
            start, end = today, today + timedelta(days=HORIZON_DAYS)
        else:
            if date == "today":
                start = today
            elif date == "tomorrow":
                start = today + timedelta(days=1)
            else:
                start = day(date)
            end = start + timedelta(days=1)
        args: list[str | int] = [now, local_epoch(start), local_epoch(end)]
        clauses = ["s.starts_at_utc>?", "s.starts_at_utc>=?", "s.starts_at_utc<?"]
        with self.transaction() as conn:
            if doctor_name is not None:
                clauses.append("d.id=?")
                args.append(self._doctor(conn, doctor_key(doctor_name)))
            if specialty is not None:
                clauses.append("d.specialty=? COLLATE NOCASE")
                args.append(label(specialty, 80))
            rows = conn.execute(
                "SELECT "
                + SLOT_FIELDS
                + " FROM available_slots AS s "
                + SLOT_JOIN
                + " WHERE "
                + " AND ".join(clauses)
                + " ORDER BY s.starts_at_utc,d.id LIMIT 7",
                args,
            ).fetchall()
        return {
            "status": "available" if rows else "no_availability",
            "timezone": "Asia/Kolkata",
            "options": [option(r) for r in rows[:6]],
            "has_more": len(rows) > 6,
        }

    def snapshot(self) -> Result:
        now = int(self.clock())
        end = datetime.fromtimestamp(now, CLINIC_TIME).date() + timedelta(days=HORIZON_DAYS)
        with self.transaction() as conn:
            revision = self._revision(conn)
            doctors = [dict(r) for r in conn.execute("SELECT id,name,specialty FROM doctors ORDER BY name")]
            rows = conn.execute(
                "SELECT "
                + SLOT_FIELDS
                + ", b.slot_id IS NOT NULL AS booked FROM slots AS s "
                + SLOT_JOIN
                + "LEFT JOIN public_bookings AS b ON b.slot_id=s.id "
                "WHERE s.starts_at_utc>? AND s.starts_at_utc<? ORDER BY s.starts_at_utc,d.id",
                (now, local_epoch(end)),
            ).fetchall()
        return {
            "revision": revision,
            "as_of_utc": now,
            "timezone": "Asia/Kolkata",
            "doctors": doctors,
            "available_slots": [option(r) for r in rows if not r["booked"]],
            "appointments": [option(r) for r in rows if r["booked"]],
        }

    @staticmethod
    def _revision(conn: sqlite3.Connection) -> int:
        return conn.execute("SELECT COALESCE(MAX(sequence),0) FROM schedule_events").fetchone()[0]

    def events(self, after: int) -> tuple[int, list[Result]]:
        with self.transaction() as conn:
            latest = self._revision(conn)
            rows = conn.execute(
                "SELECT sequence,kind,slot_id FROM schedule_events WHERE sequence>? "
                "ORDER BY sequence LIMIT 128",
                (after,),
            ).fetchall()
            return latest, [dict(r) for r in rows]

    def book(self, intent: Booking, digest: bytes, request_id: str) -> Result:
        with self.transaction(write=True) as conn:
            doctor = self._doctor(conn, intent.doctor)
            start = local_epoch(intent.date, intent.time)
            previous = conn.execute(
                "SELECT "
                + SLOT_FIELDS
                + ", a.id AS reference,a.phone_digest,a.patient_name "
                + APPOINTMENT_JOIN
                + "WHERE a.booking_request_id=?",
                (request_id,),
            ).fetchone()
            if previous:
                if (
                    previous["phone_digest"],
                    previous["doctor_id"],
                    previous["starts_at_utc"],
                    previous["patient_name"],
                ) != (digest, doctor, start, intent.patient):
                    raise ClinicError("request_conflict", "The request does not match its original booking.")
                return receipt(previous, "booked")
            now = int(self.clock())
            row = conn.execute(
                "SELECT "
                + SLOT_FIELDS
                + " FROM available_slots AS s "
                + SLOT_JOIN
                + "WHERE d.id=? AND s.starts_at_utc=? AND s.starts_at_utc>?",
                (doctor, start, now),
            ).fetchone()
            if row is None:
                raise ClinicError("slot_unavailable", "That slot is unavailable. Check the schedule again.")
            for _ in range(5):
                ref = "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(10))
                inserted = conn.execute(
                    "INSERT INTO appointments(id,slot_id,phone_digest,patient_name,booking_request_id,booked_at_utc) "
                    "VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                    (ref, row["slot_id"], digest, intent.patient, request_id, now),
                )
                if inserted.rowcount:
                    return {"status": "booked", "appointment_id": ref, "slot": option(row)}
            raise ClinicError("clinic_busy", "A reference could not be allocated. Retry the same request.")

    def resolve_cancellation(self, digest: bytes, selector: Selector) -> str:
        # Resolve once, then bind the read-back to this exact reference so a replacement cannot be cancelled.
        with self.transaction() as conn:
            where = ["a.phone_digest=?", "a.cancelled_at_utc IS NULL", "s.starts_at_utc>?"]
            args: list[bytes | str | int] = [digest, int(self.clock())]
            if selector.reference is not None:
                where.append("a.id=?")
                args.append(selector.reference)
            if selector.doctor is not None:
                where.append("d.id=?")
                args.append(self._doctor(conn, selector.doctor))
            if selector.date is not None:
                where.extend(["s.starts_at_utc>=?", "s.starts_at_utc<?"])
                args.extend([local_epoch(selector.date), local_epoch(selector.date + timedelta(days=1))])
            if selector.time is not None:
                where.append("strftime('%H:%M',s.starts_at_utc,'unixepoch','+330 minutes')=?")
                args.append(selector.time)
            rows = conn.execute(
                "SELECT a.id"
                + APPOINTMENT_JOIN
                + "WHERE "
                + " AND ".join(where)
                + " ORDER BY s.starts_at_utc,a.id LIMIT 2",
                args,
            ).fetchall()
        if not rows:
            raise ClinicError("appointment_not_found", "No matching upcoming appointment was found.")
        if len(rows) != 1:
            raise ClinicError("ambiguous_appointment", "Ask for the doctor, date, time or booking reference.")
        return rows[0][0]

    def cancel(self, reference: str, digest: bytes, request_id: str) -> Result:
        with self.transaction(write=True) as conn:
            columns = (
                "SELECT " + SLOT_FIELDS + ", a.id AS reference,a.phone_digest,a.cancellation_request_id "
            )
            prior = conn.execute(
                columns + APPOINTMENT_JOIN + "WHERE a.cancellation_request_id=?", (request_id,)
            ).fetchone()
            if prior:
                if prior["phone_digest"] != digest or prior["reference"] != reference:
                    raise ClinicError(
                        "request_conflict", "The request does not match its original cancellation."
                    )
                return receipt(prior, "cancelled")
            now = int(self.clock())
            row = conn.execute(
                columns
                + APPOINTMENT_JOIN
                + "WHERE a.id=? AND a.phone_digest=? AND a.cancelled_at_utc IS NULL AND s.starts_at_utc>?",
                (reference, digest, now),
            ).fetchone()
            if row is None:
                raise ClinicError("appointment_not_found", "No matching upcoming appointment was found.")
            conn.execute(
                "UPDATE appointments SET cancelled_at_utc=MAX(booked_at_utc,?),cancellation_request_id=? "
                "WHERE id=? AND phone_digest=? AND cancelled_at_utc IS NULL",
                (now, request_id, reference, digest),
            )
            return receipt(row, "cancelled")
