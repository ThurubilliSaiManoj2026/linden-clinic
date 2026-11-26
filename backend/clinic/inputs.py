"""Canonical values shared by the database and the per-call tool boundary."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date as Date
from datetime import datetime
from datetime import time as Time
from typing import Any

import phonenumbers

from .bootstrap import CLINIC_TIME

Result = dict[str, Any]


class ClinicError(Exception):
    """A bounded error safe to translate to a tool result or a public API error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code

    def result(self) -> Result:
        return {"status": self.code, "message": str(self)}


def label(value: object, limit: int) -> str:
    if not isinstance(value, str) or len(value) > 2 * limit:
        raise ClinicError("invalid_input", "Supply a short text value.")
    if any(unicodedata.category(ch).startswith("C") for ch in value):
        raise ClinicError("invalid_input", "Control characters are not accepted.")
    clean = " ".join(unicodedata.normalize("NFC", value).split())
    if not 1 <= len(clean) <= limit:
        raise ClinicError("invalid_input", "Text is empty or too long.")
    return clean


def doctor_key(value: str) -> str:
    name = re.sub(r"^(?:dr\.?|doctor)\s+", "", label(value, 100), flags=re.IGNORECASE).casefold()
    return name.replace("-", " ")


def phone(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"\+?[0-9 ()-]{5,32}", value.strip()):
        raise ClinicError("invalid_phone", "Ask for the phone number including its country code.")
    try:
        parsed = phonenumbers.parse(value.strip(), "IN")
    except phonenumbers.NumberParseException:
        raise ClinicError("invalid_phone", "Ask the caller to repeat the phone number.") from None
    if not phonenumbers.is_valid_number(parsed):
        raise ClinicError("invalid_phone", "Ask the caller to repeat the number with its country code.")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def day(value: str) -> Date:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ClinicError("invalid_date", "Use a clinic date in YYYY-MM-DD format.")
    try:
        parsed = Date.fromisoformat(value)
        if not 1970 <= parsed.year <= 9998:
            raise ValueError
        return parsed
    except ValueError:
        raise ClinicError("invalid_date", "Supply a valid clinic calendar date.") from None


def slot_time(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ClinicError("invalid_time", "Use clinic time in 24-hour HH:MM format.")
    return value


def local_epoch(date: Date, clock: str = "00:00") -> int:
    return int(datetime.combine(date, Time.fromisoformat(clock), CLINIC_TIME).timestamp())


@dataclass(frozen=True)
class Booking:
    number: str
    doctor: str
    date: Date
    time: str
    patient: str

    @classmethod
    def parse(cls, number: str, doctor: str, date: str, time: str, patient: str) -> Booking:
        return cls(phone(number), doctor_key(doctor), day(date), slot_time(time), label(patient, 80))


@dataclass(frozen=True)
class Selector:
    reference: str | None = None
    doctor: str | None = None
    date: Date | None = None
    time: str | None = None

    @classmethod
    def parse(cls, value: str | Mapping[str, str]) -> Selector:
        if isinstance(value, str):
            ref = label(value, 10).upper()
            if not re.fullmatch(r"[0-9A-Z]{10}", ref):
                raise ClinicError("invalid_reference", "Use the ten-character booking reference.")
            return cls(reference=ref)
        if not isinstance(value, Mapping) or set(value) - {"doctor_name", "date", "time_slot"}:
            raise ClinicError("invalid_input", "Supply a booking reference or doctor, date and time fields.")
        return cls(
            doctor=doctor_key(value["doctor_name"]) if "doctor_name" in value else None,
            date=day(value["date"]) if "date" in value else None,
            time=slot_time(value["time_slot"]) if "time_slot" in value else None,
        )
