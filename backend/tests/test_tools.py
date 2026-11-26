"""Run the three tools against real Phase 1 databases with a fixed clinic clock."""

from __future__ import annotations

import hashlib
import hmac
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from backend.clinic.bootstrap import seed_database
from backend.clinic.inputs import Booking, ClinicError, Result, local_epoch, phone
from backend.clinic.schedule import Schedule
from backend.clinic.tools import CallTools

DAY = date(2026, 11, 25)
NUMBER = "+1 (202) 555-0123"
OTHER = "+1 (202) 555-0142"
# Test fixture only. Production receives the stable secret from server configuration.
KEY = hashlib.sha256(b"clinic test fixture only").digest()
BOOKING = (NUMBER, "Dr. Asha Rao", DAY.isoformat(), "09:00", "Demo Guest")


def confirm(call: CallTools, challenge: Result) -> None:
    if challenge["status"] != "readback_required":
        raise AssertionError(challenge)
    token = challenge["challenge_id"]
    call.readback_played(token)
    if not call.verbal_response(token, "Yes.", is_final=True):
        raise AssertionError("Completed read-back followed by yes must arm this action")


class ToolTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "clinic.sqlite3"
        self.now = local_epoch(DAY, "08:00")
        seed_database(self.path, DAY)
        self.schedule = Schedule(self.path, lambda: self.now)
        self.call = CallTools(self.schedule, KEY)

    def booked(self, args: tuple[str, ...] = BOOKING) -> Result:
        confirm(self.call, self.call.prepare_booking(*args))
        self.assertEqual(self.call.eligible_mutation, "book_appointment")
        result = self.call.book_appointment(*args)
        self.assertEqual(result["status"], "booked")
        self.assertIsNone(self.call.eligible_mutation)
        return result

    def test_lookup_filters_date_specialty_and_name(self) -> None:
        found = self.call.check_doctor_availability("asha-rao", "cardiology", "today")
        self.assertEqual([r["time_slot"] for r in found["options"]], ["09:00", "09:30", "14:00", "14:30"])
        found = self.call.check_doctor_availability(specialty="General Medicine", date="tomorrow")
        self.assertTrue(found["has_more"])
        self.assertEqual({r["doctor_name"] for r in found["options"]}, {"Dr Meera Iyer", "Dr Ravi Sen"})
        self.assertEqual({r["date"] for r in found["options"]}, {"2026-11-26"})
        self.assertEqual(
            self.call.check_doctor_availability("Asha Rao", "Dermatology")["status"], "no_availability"
        )
        self.assertEqual(self.call.check_doctor_availability("Unknown")["status"], "doctor_not_found")

    def test_past_booked_and_sunday_slots_are_excluded(self) -> None:
        self.booked()
        self.now = local_epoch(DAY, "09:30")
        rows = self.call.check_doctor_availability("Asha Rao", date="today")["options"]
        self.assertEqual([r["time_slot"] for r in rows], ["14:00", "14:30"])
        self.assertEqual(self.call.check_doctor_availability(date="2026-11-29")["options"], [])
        self.assertEqual(self.call.check_doctor_availability(date="2026-11-24")["options"], [])

    def test_validation_before_writes(self) -> None:
        for invalid in ("2026-02-30", "20261125", "later", "9999-12-31"):
            self.assertEqual(self.call.check_doctor_availability(date=invalid)["status"], "invalid_date")
        for index, bad, status in [
            (0, "user@example.com", "invalid_phone"),
            (3, "9am", "invalid_time"),
            (4, "bad\x00name", "invalid_input"),
            (4, " ", "invalid_input"),
        ]:
            args = list(BOOKING)
            args[index] = bad
            self.assertEqual(self.call.prepare_booking(*args)["status"], status)
        self.assertEqual(self.schedule.snapshot()["appointments"], [])

    def test_readback_finality_and_interruption(self) -> None:
        self.assertEqual(self.call.book_appointment(*BOOKING)["status"], "confirmation_required")
        prompt = self.call.prepare_booking(*BOOKING)
        self.assertEqual(prompt["readback"], "plus one two zero two five five five zero one two three")
        token = prompt["challenge_id"]
        self.assertFalse(self.call.verbal_response(token, "yes", is_final=True))
        self.call.readback_played(token)
        self.assertFalse(self.call.verbal_response(token, "yes", is_final=True))
        prompt = self.call.prepare_booking(*BOOKING)
        token = prompt["challenge_id"]
        self.call.readback_played(token)
        self.assertFalse(self.call.verbal_response(token, "yes", is_final=False))
        self.assertEqual(self.call.book_appointment(*BOOKING)["status"], "confirmation_required")
        self.assertFalse(self.call.verbal_response(token, "yes, but change the last digit", is_final=True))
        self.assertFalse(self.call.verbal_response(token, "yes", is_final=True))
        prompt = self.call.prepare_booking(*BOOKING)
        self.call.invalidate()
        self.call.readback_played(prompt["challenge_id"])
        self.assertFalse(self.call.verbal_response(prompt["challenge_id"], "yes", is_final=True))
        self.assertEqual(self.schedule.snapshot()["appointments"], [])

    def test_challenge_is_bound_to_call_action_and_patient(self) -> None:
        old = self.call.prepare_booking(*BOOKING)
        fresh = self.call.prepare_booking(*BOOKING)
        self.call.readback_played(old["challenge_id"])
        self.assertFalse(self.call.verbal_response(old["challenge_id"], "yes", is_final=True))
        confirm(self.call, fresh)
        separate = CallTools(self.schedule, KEY)
        self.assertEqual(separate.book_appointment(*BOOKING)["status"], "confirmation_required")
        self.assertEqual(
            self.call.book_appointment(*BOOKING[:-1], "Another name")["status"], "confirmation_required"
        )
        self.assertEqual(self.call.book_appointment(*BOOKING)["status"], "confirmation_required")
        confirm(self.call, self.call.prepare_booking(*BOOKING))
        self.assertEqual(self.call.cancel_appointment(NUMBER, {})["status"], "confirmation_required")
        self.call.close()
        self.assertEqual(self.call.prepare_booking(*BOOKING)["status"], "call_ended")

    def test_number_correction_requires_fresh_confirmation(self) -> None:
        confirm(self.call, self.call.prepare_booking(*BOOKING))
        corrected = (OTHER, *BOOKING[1:])
        self.assertEqual(self.call.book_appointment(*corrected)["status"], "confirmation_required")
        self.assertEqual(self.call.book_appointment(*BOOKING)["status"], "confirmation_required")
        self.booked(corrected)

    def test_book_and_cancel_replays_and_phone_scope(self) -> None:
        first = self.booked()
        self.assertEqual(self.call.book_appointment(*BOOKING), first)
        ref = first["appointment_id"]
        self.assertEqual(self.call.prepare_cancellation(OTHER, ref)["status"], "appointment_not_found")
        self.assertEqual(self.call.cancel_appointment(NUMBER, ref)["status"], "confirmation_required")
        details = {"doctor_name": "Asha Rao", "date": DAY.isoformat(), "time_slot": "09:00"}
        confirm(self.call, self.call.prepare_cancellation(NUMBER, details))
        result = self.call.cancel_appointment(NUMBER, details)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(self.call.cancel_appointment(NUMBER, ref), result)
        self.assertEqual([r["kind"] for r in self.schedule.events(192)[1]], ["booked", "cancelled"])
        self.assertEqual(
            self.call.check_doctor_availability("Asha Rao", date="today")["options"][0]["time_slot"], "09:00"
        )
        with closing(sqlite3.connect(self.path)) as conn:
            (digest,) = conn.execute("SELECT phone_digest FROM appointments").fetchone()
        self.assertEqual(digest, hmac.digest(KEY, b"+12025550123", "sha256"))
        self.assertEqual(phone("09876543210"), phone("+919876543210"))

    def test_ambiguous_cancellation_requires_disambiguation(self) -> None:
        self.booked()
        self.booked((*BOOKING[:3], "09:30", BOOKING[4]))
        self.assertEqual(self.call.prepare_cancellation(NUMBER, {})["status"], "ambiguous_appointment")
        self.assertEqual(self.call.cancel_appointment(NUMBER, {})["status"], "confirmation_required")
        details = {"doctor_name": "Asha Rao", "time_slot": "09:30"}
        confirm(self.call, self.call.prepare_cancellation(NUMBER, details))
        self.assertEqual(self.call.cancel_appointment(NUMBER, details)["status"], "cancelled")
        self.assertEqual([r["time_slot"] for r in self.schedule.snapshot()["appointments"]], ["09:00"])

    def test_stale_cancellation_cannot_touch_replacement(self) -> None:
        first = self.booked()
        other_call = CallTools(self.schedule, KEY)
        confirm(other_call, other_call.prepare_cancellation(NUMBER, {}))
        ref = first["appointment_id"]
        confirm(self.call, self.call.prepare_cancellation(NUMBER, ref))
        self.call.cancel_appointment(NUMBER, ref)
        second = self.booked()
        self.assertNotEqual(second["appointment_id"], ref)
        self.assertEqual(other_call.cancel_appointment(NUMBER, {})["status"], "appointment_not_found")
        self.assertEqual(len(self.schedule.snapshot()["appointments"]), 1)

    def test_retry_request_id_cannot_change_payload(self) -> None:
        intent = Booking.parse(*BOOKING)
        digest = hmac.digest(KEY, intent.number.encode(), "sha256")
        original = self.schedule.book(intent, digest, "request-001")
        with self.assertRaises(ClinicError) as err:
            self.schedule.book(Booking.parse(*BOOKING[:-1], "Changed"), digest, "request-001")
        self.assertEqual(err.exception.code, "request_conflict")
        self.schedule.cancel(original["appointment_id"], digest, "cancel-001")
        with self.assertRaises(ClinicError) as err:
            self.schedule.cancel(original["appointment_id"], bytes(32), "cancel-001")
        self.assertEqual(err.exception.code, "request_conflict")

    def test_slot_race_via_actual_confirmed_tools(self) -> None:
        barrier = Barrier(8, timeout=10)

        def compete(_: int) -> str:
            call = CallTools(self.schedule, KEY)
            confirm(call, call.prepare_booking(*BOOKING))
            barrier.wait()
            return call.book_appointment(*BOOKING)["status"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(compete, range(8)))
        self.assertEqual(outcomes.count("booked"), 1)
        self.assertEqual(outcomes.count("slot_unavailable"), 7)
        self.assertEqual(self.schedule.events(192)[0], 193)

    def test_busy_writer_can_retry_same_confirmed_action(self) -> None:
        confirm(self.call, self.call.prepare_booking(*BOOKING))
        with closing(sqlite3.connect(self.path, isolation_level=None)) as competing:
            competing.execute("BEGIN IMMEDIATE")
            with patch("backend.clinic.schedule.BUSY_SECONDS", 0):
                self.assertEqual(self.call.book_appointment(*BOOKING)["status"], "clinic_busy")
            competing.rollback()
        booked = self.call.book_appointment(*BOOKING)
        self.assertEqual(booked["status"], "booked")
        self.assertEqual(self.call.book_appointment(*BOOKING), booked)
        self.assertEqual(self.schedule.events(192)[0], 193)

    def test_event_write_failure_rolls_back_booking_and_same_action_recovers(self) -> None:
        confirm(self.call, self.call.prepare_booking(*BOOKING))
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute(
                "CREATE TRIGGER fail_event BEFORE INSERT ON schedule_events "
                "BEGIN SELECT RAISE(ABORT,'test fault'); END"
            )
            self.assertEqual(self.call.book_appointment(*BOOKING)["status"], "database_unavailable")
            self.assertEqual(self.schedule.snapshot()["appointments"], [])
            self.assertEqual(self.schedule.events(192), (192, []))
            db.execute("DROP TRIGGER fail_event")
        self.assertEqual(self.call.book_appointment(*BOOKING)["status"], "booked")
        self.assertEqual(self.schedule.events(192)[0], 193)

    def test_start_time_rechecked_at_mutation(self) -> None:
        confirm(self.call, self.call.prepare_booking(*BOOKING))
        self.now = local_epoch(DAY, "09:00")
        self.assertEqual(self.call.book_appointment(*BOOKING)["status"], "slot_unavailable")
        self.assertEqual(self.schedule.events(192)[1], [])
