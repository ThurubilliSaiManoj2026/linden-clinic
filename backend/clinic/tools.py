"""One tool set per live call. Only trusted media events may arm a write."""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import wraps
from threading import RLock
from typing import Literal, Never, ParamSpec

from .inputs import Booking, ClinicError, Result, Selector, phone
from .schedule import Schedule

P = ParamSpec("P")


def structured(fn: Callable[P, Result]) -> Callable[P, Result]:
    """Expose stable tool outcomes while preserving the signature for function registration."""

    @wraps(fn)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> Result:
        try:
            return fn(*args, **kwargs)
        except ClinicError as exc:
            return exc.result()

    return wrapped


@dataclass(frozen=True)
class Cancellation:
    number: str
    selector: Selector
    reference: str


@dataclass
class Readback:
    request_id: str
    intent: Booking | Cancellation
    stage: Literal["playing", "awaiting_answer", "confirmed", "completed"] = "playing"


class CallTools:
    """Bind to one server-owned transport session; never share this object between calls."""

    def __init__(self, schedule: Schedule, phone_key: bytes) -> None:
        if not isinstance(phone_key, bytes) or len(phone_key) != 32:
            raise ValueError("phone_key must be a stable 32-byte server secret")
        self.schedule = schedule
        self._key = phone_key
        self._pending: Readback | None = None
        self._closed = False
        # Sync handlers run in worker threads. Serialize media callbacks and mutations per call.
        self._lock = RLock()

    def _digest(self, number: str) -> bytes:
        return hmac.digest(self._key, number.encode("ascii"), "sha256")

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._pending = None

    def invalidate(self) -> None:
        """Call on barge-in during read-back, correction, or changed action details."""
        with self._lock:
            self._pending = None

    def _start(self, intent: Booking | Cancellation) -> Result:
        if self._closed:
            raise ClinicError("call_ended", "The call has ended.")
        token = secrets.token_hex(16)
        self._pending = Readback(token, intent)
        words = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
        spoken = "plus " + " ".join(words[int(digit)] for digit in intent.number[1:])
        return {"status": "readback_required", "challenge_id": token, "readback": spoken}

    @structured
    def prepare_booking(
        self, phone_number: str, doctor_name: str, date: str, time_slot: str, patient_name: str
    ) -> Result:
        with self._lock:
            self._pending = None
            return self._start(Booking.parse(phone_number, doctor_name, date, time_slot, patient_name))

    @structured
    def prepare_cancellation(
        self, phone_number: str, appointment_id_or_details: str | Mapping[str, str]
    ) -> Result:
        with self._lock:
            self._pending = None
            if self._closed:
                raise ClinicError("call_ended", "The call has ended.")
            number = phone(phone_number)
            selector = Selector.parse(appointment_id_or_details)
            ref = self.schedule.resolve_cancellation(self._digest(number), selector)
            return self._start(Cancellation(number, selector, ref))

    def readback_played(self, challenge_id: str) -> None:
        """Only the transport's completed playback for the current prompt can advance the turn."""
        with self._lock:
            if (
                self._pending
                and self._pending.request_id == challenge_id
                and self._pending.stage == "playing"
            ):
                self._pending.stage = "awaiting_answer"

    def verbal_response(self, challenge_id: str, transcript: str, *, is_final: bool) -> bool:
        with self._lock:
            pending = self._pending
            if not pending or pending.request_id != challenge_id or not is_final:
                return False
            if pending.stage in {"confirmed", "completed"}:
                return False
            answer = " ".join(
                transcript.lower().replace(",", " ").replace("’", "'").strip(" .!?\t\r\n").split()
            )
            if pending.stage != "awaiting_answer" or answer not in {
                "yes",
                "yes please",
                "yes that's correct",
                "yes that is correct",
                "correct",
                "that's correct",
                "that is correct",
                "i confirm",
            }:
                self._pending = None
                return False
            pending.stage = "confirmed"
            return True

    @property
    def eligible_mutation(self) -> str | None:
        """Phase 3 may expose only this write tool on the current model turn."""
        with self._lock:
            if self._pending is None or self._pending.stage != "confirmed":
                return None
            return "book_appointment" if isinstance(self._pending.intent, Booking) else "cancel_appointment"

    def _confirmed(self) -> Readback:
        if self._closed:
            raise ClinicError("call_ended", "The call has ended.")
        if not self._pending or self._pending.stage not in {"confirmed", "completed"}:
            raise ClinicError(
                "confirmation_required", "Read back the phone number and obtain an explicit yes."
            )
        return self._pending

    def _mismatch(self) -> Never:
        self._pending = None
        raise ClinicError(
            "confirmation_required", "The details changed. Read back the number and confirm again."
        )

    @structured
    def check_doctor_availability(
        self, doctor_name: str | None = None, specialty: str | None = None, date: str | None = None
    ) -> Result:
        return self.schedule.availability(doctor_name, specialty, date)

    @structured
    def book_appointment(
        self, phone_number: str, doctor_name: str, date: str, time_slot: str, patient_name: str
    ) -> Result:
        with self._lock:
            pending = self._confirmed()
            try:
                intent = Booking.parse(phone_number, doctor_name, date, time_slot, patient_name)
                if pending.intent != intent:
                    self._mismatch()
                result = self.schedule.book(intent, self._digest(intent.number), pending.request_id)
                pending.stage = "completed"
                return result
            except ClinicError as exc:
                if exc.code not in {"clinic_busy", "database_unavailable"}:
                    self._pending = None
                raise

    @structured
    def cancel_appointment(
        self, phone_number: str, appointment_id_or_details: str | Mapping[str, str]
    ) -> Result:
        with self._lock:
            pending = self._confirmed()
            try:
                intent = pending.intent
                selector = Selector.parse(appointment_id_or_details)
                if not isinstance(intent, Cancellation) or phone(phone_number) != intent.number:
                    self._mismatch()
                if selector not in (intent.selector, Selector(reference=intent.reference)):
                    self._mismatch()
                result = self.schedule.cancel(
                    intent.reference, self._digest(intent.number), pending.request_id
                )
                pending.stage = "completed"
                return result
            except ClinicError as exc:
                if exc.code not in {"clinic_busy", "database_unavailable"}:
                    self._pending = None
                raise
