"""Bind model calls to finalized caller speech and a completed browser read-back."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import aiohttp
import phonenumbers
from backend.clinic.inputs import ClinicError, Result, phone
from backend.clinic.schedule import Schedule
from backend.clinic.tools import CallTools

from .readback import Clip

DIGITS = dict(zip("zero one two three four five six seven eight nine".split(), "0123456789"))
DIGITS.update({"oh": "0", "plus": "+"})
WORDS = re.compile(r"\b(?:(double|triple)\s+)?(" + "|".join(DIGITS) + r")\b", re.I)


def heard_numbers(text: str) -> set[str]:
    def replace(match: re.Match) -> str:
        digit = DIGITS[match[2].lower()]
        return digit * {"double": 2, "triple": 3}.get((match[1] or "").lower(), 1)

    digits = WORDS.sub(replace, text)
    # Restore contiguous digits even when the recognizer puts a comma between spoken groups.
    digits = re.sub(r"(?<=[+0-9])[,\s]+(?=[0-9])", "", digits)
    return {
        phonenumbers.format_number(m.number, phonenumbers.PhoneNumberFormat.E164)
        for m in phonenumbers.PhoneNumberMatcher(digits, "IN", max_tries=32)
    }


@dataclass
class Draft:
    tools: CallTools
    token: str
    action: str
    clip: Clip
    earliest_end: float | None = None
    played_at: float | None = None
    answer_started: bool = False
    completed: bool = False


class VoiceTurns:
    def __init__(
        self,
        schedule: Schedule,
        key: bytes,
        emit: Callable[[Result], None],
        render: Callable[[str], Awaitable[Clip]],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.schedule, self.key = schedule, key
        self.emit, self.render, self.clock = emit, render, clock
        self.number: str | None = None
        self.draft: Draft | None = None
        self.generation = 0
        self.closed = False
        self.speaking = False
        self._serial = asyncio.Lock()

    def discard(self) -> None:
        if self.draft:
            self.emit({"type": "stop-readback", "id": self.draft.token})
        self.draft = None
        self.generation += 1

    def close(self) -> None:
        self.closed = True
        self.number = None
        self.discard()

    def speech_started(self, vad_delay: float) -> None:
        self.speaking = True
        d = self.draft
        if d and d.played_at is not None and self.clock() - vad_delay >= d.played_at and not d.answer_started:
            d.answer_started = True
        else:
            self.discard()

    def final_turn(self, text: str) -> None:
        self.speaking = False
        numbers = heard_numbers(text)
        if numbers:
            self.number = next(iter(numbers)) if len(numbers) == 1 else None
        elif re.search(
            r"\b(?:wrong number|change my number|correct my number|last digit|new number)\b", text, re.I
        ):
            self.number = None
        d = self.draft
        if d and not (d.answer_started and d.tools.verbal_response(d.token, text, is_final=True)):
            self.discard()

    @property
    def eligible(self) -> str | None:
        return self.draft.tools.eligible_mutation if self.draft else None

    def fetch(self, token: str) -> bytes | None:
        d = self.draft
        if not d or token != d.token or d.earliest_end is not None:
            return None
        d.earliest_end = self.clock() + d.clip.seconds
        return d.clip.audio

    def playback_ended(self, token: str) -> None:
        d = self.draft
        if not d or d.token != token or d.played_at is not None:
            return
        if self.speaking or d.earliest_end is None or self.clock() < d.earliest_end:
            self.discard()
            return
        d.tools.readback_played(token)
        d.played_at = self.clock()

    async def invoke(self, name: str, arguments: dict) -> Result:
        generation = self.generation
        async with self._serial:
            if self.closed or self.generation != generation:
                return {"status": "turn_changed"}
            try:
                return await self._invoke(name, dict(arguments))
            except (TypeError, ClinicError, ValueError):
                if name != "check_doctor_availability":
                    self.discard()
                return {
                    "status": "invalid_details",
                    "message": "Ask for the complete, clearly stated details.",
                }

    async def _invoke(self, name: str, args: dict) -> Result:
        if name == "check_doctor_availability":
            result = await asyncio.to_thread(
                CallTools(self.schedule, self.key).check_doctor_availability, **args
            )
            if not self.closed:
                self.emit(
                    {"type": "lookup", "status": result["status"], "options": result.get("options", [])}
                )
            return result
        if self.speaking:
            return {"status": "wait_for_caller"}
        if name not in {"prepare_booking", "prepare_cancellation", "book_appointment", "cancel_appointment"}:
            return {"status": "unknown_tool"}
        if name in {"prepare_cancellation", "cancel_appointment"}:
            details = args.get("appointment_id_or_details")
            if isinstance(details, dict) and "reference" in details:
                if set(details) != {"reference"}:
                    self.discard()
                    return {"status": "use_reference_or_details"}
                args["appointment_id_or_details"] = details["reference"]
        try:
            supplied = phone(args.get("phone_number", ""))
        except ClinicError:
            supplied = None
        if self.number is None or supplied != self.number:
            self.discard()
            return {
                "status": "need_spoken_number",
                "message": "Ask the caller to say the whole phone number in one turn.",
            }
        if name in {"book_appointment", "cancel_appointment"}:
            d = self.draft
            if not d or name != d.action or (not d.completed and d.tools.eligible_mutation != name):
                self.discard()
                return {"status": "confirmation_required"}
            # On retry the same prepared intent retains its database request ID.
            result = await asyncio.to_thread(getattr(d.tools, name), **args)
            if result["status"] in {"booked", "cancelled"}:
                if not d.completed and not self.closed:
                    self.emit({"type": "receipt", **result})
                d.completed = True
            elif result["status"] not in {"clinic_busy", "database_unavailable"} and self.draft is d:
                self.discard()
            return result
        self.discard()
        generation = self.generation
        tools = CallTools(self.schedule, self.key)
        result = await asyncio.to_thread(getattr(tools, name), **args)
        if result["status"] != "readback_required":
            return result
        action = "book_appointment" if name == "prepare_booking" else "cancel_appointment"
        verb = "book" if action == "book_appointment" else "cancel"
        text = f"Before I {verb}, I heard {result['readback']}. Is that correct?"
        if generation != self.generation or self.closed:
            return {"status": "turn_changed"}
        try:
            clip = await self.render(text)
        except (aiohttp.ClientError, TimeoutError, OSError, RuntimeError, ValueError):
            return {
                "status": "readback_failed",
                "message": "Read-back audio failed. Ask the caller to try again.",
            }
        if generation != self.generation or self.closed:
            return {"status": "turn_changed"}
        self.draft = Draft(tools, result["challenge_id"], action, clip)
        self.emit({"type": "readback", "id": self.draft.token, "text": text})
        return {"status": "awaiting_spoken_confirmation"}
