"""Offline browser fixture. Only provider responses are scripted; use a private loopback database."""

from __future__ import annotations

import io
import math
import secrets
import struct
import wave
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import aiohttp
import uvicorn
from backend.clinic.bootstrap import CLINIC_TIME
from backend.dashboard import mount_dashboard
from backend.voice.config import Config
from backend.voice.pipeline import Services, run_call
from backend.voice.readback import Clip
from backend.voice.server import create_app
from backend.voice.turns import VoiceTurns
from google.genai import types
from pipecat.frames.frames import (
    Frame,
    LLMTextFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSTextFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.google.llm import GoogleLLMService

ORIGIN = "http://127.0.0.1:18641"
PHONE = "+12025550123"
TONE_RATE = 24000
PCM = b"".join(
    struct.pack("<h", round(4000 * math.sin(2 * math.pi * 440 * i / TONE_RATE)))
    for i in range(TONE_RATE // 2)
)


class ScriptedSTT(FrameProcessor):
    def __init__(self, day: str) -> None:
        super().__init__()
        self.lines = iter(
            (
                f"My phone is plus one two zero two five five five zero one two three. Is Dr Dev Shah free on {day}?",
                f"Book Dr Dev Shah on {day} at ten thirty in the morning. My name is Demo Guest.",
                "Yes, that's correct.",
                "Please cancel that visit.",
                "Yes, that's correct.",
            )
        )

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if direction == FrameDirection.UPSTREAM and isinstance(frame, VADUserStoppedSpeakingFrame):
            text = next(self.lines, None)
            if text:
                await self.push_frame(
                    TranscriptionFrame(
                        text, "fixture", datetime.now(CLINIC_TIME).isoformat(), finalized=True
                    )
                )
        await self.push_frame(frame, direction)


class ScriptedGemini(GoogleLLMService):
    def __init__(self, config: Config, day: str) -> None:
        super().__init__(api_key=config.google, settings=self.Settings(model=config.model))
        booking = {
            "phone_number": PHONE,
            "doctor_name": "Dr Dev Shah",
            "date": day,
            "time_slot": "10:30",
            "patient_name": "Demo Guest",
        }
        cancel = {
            "phone_number": PHONE,
            "appointment_id_or_details": {
                "doctor_name": "Dr Dev Shah",
                "date": day,
                "time_slot": "10:30",
            },
        }
        self.responses = iter(
            (
                types.Part.from_function_call(
                    name="check_doctor_availability", args={"doctor_name": "Dr Dev Shah", "date": day}
                ),
                types.Part.from_text(text="Ten thirty is available."),
                types.Part.from_function_call(name="prepare_booking", args=booking),
                types.Part.from_function_call(name="book_appointment", args=booking),
                types.Part.from_text(text="Your appointment is booked."),
                types.Part.from_function_call(name="prepare_cancellation", args=cancel),
                types.Part.from_function_call(name="cancel_appointment", args=cancel),
                types.Part.from_text(text="Your appointment is cancelled."),
            )
        )

    async def _stream_response(
        self, context: LLMContext
    ) -> AsyncIterator[types.GenerateContentResponse]:
        # Feed the actual Google adapter at its network boundary, including its function dispatcher.
        part = next(self.responses, None)
        if part is None:
            raise AssertionError("Unexpected extra inference")
        if part.function_call and part.function_call.name not in {
            s.name for s in context.tools.standard_tools
        }:
            raise AssertionError("Requested tool was not eligible during this turn")
        yield types.GenerateContentResponse(
            candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))]
        )


class ToneTTS(FrameProcessor):
    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, (TTSSpeakFrame, LLMTextFrame)) and direction == FrameDirection.DOWNSTREAM:
            await self.push_frame(TTSStartedFrame())
            await self.push_frame(TTSAudioRawFrame(PCM, TONE_RATE, 1))
            await self.push_frame(TTSTextFrame(frame.text, text_type="sentence"))
            await self.push_frame(TTSStoppedFrame())
        else:
            await self.push_frame(frame, direction)


async def confirmation_audio(config: Config, http: aiohttp.ClientSession, text: str) -> Clip:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, TONE_RATE, 0, "NONE", "not compressed"))
        wav.writeframes(PCM)
    return Clip(stream.getvalue(), len(PCM) / (2 * TONE_RATE))


def services(config: Config, turns: VoiceTurns) -> Services:
    day = turns.schedule.today() + timedelta(days=1)
    if day.weekday() == 6:
        day += timedelta(days=1)
    return Services(ScriptedSTT(day.isoformat()), ScriptedGemini(config, day.isoformat()), ToneTTS())


def main() -> None:
    with TemporaryDirectory() as folder:
        cfg = Config(
            secrets.token_hex(16),
            secrets.token_hex(16),
            "testVoice",
            secrets.token_bytes(32),
            origin=ORIGIN,
        )
        app = create_app(cfg, Path(folder) / "clinic.sqlite3", partial(run_call, services=services))
        # Both browser and server are on this machine. Keep ICE gathering local to the test.
        with (
            patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]),
            patch("backend.voice.server.synthesize", confirmation_audio),
        ):
            uvicorn.run(
                mount_dashboard(app), host="127.0.0.1", port=18641, ws="none", log_level="warning"
            )


if __name__ == "__main__":
    main()
