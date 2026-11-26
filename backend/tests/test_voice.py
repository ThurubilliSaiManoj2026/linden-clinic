"""Exercise spoken confirmation across media events, tool calls and the real SQLite store."""

from __future__ import annotations

import asyncio
import io
import json
import os
import tempfile
import unittest
import wave
from datetime import date
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np
from backend.clinic.bootstrap import seed_database
from backend.clinic.inputs import ClinicError, local_epoch
from backend.clinic.schedule import Schedule
from backend.voice.config import Config
from backend.voice.pipeline import provider_services, tool_schemas
from backend.voice.readback import Clip, decode_mp3
from backend.voice.server import create_app
from backend.voice.turns import VoiceTurns, heard_numbers
from fastapi.testclient import TestClient
from google.genai.types import GenerateContentConfig
from pipecat.processors.aggregators.llm_context import LLMContext

DAY = date(2026, 11, 25)
ARGS = dict(
    phone_number="+12025550123",
    doctor_name="Dr Asha Rao",
    date="2026-11-26",
    time_slot="09:00",
    patient_name="Demo Guest",
)
SPOKEN = "My number is plus one two zero two five five five zero one two three."
KEY = bytes(range(32))


class VoiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = Path(temp.name) / "test.sqlite3"
        seed_database(db, DAY)
        self.schedule = Schedule(db, lambda: local_epoch(DAY, "08:00"))
        self.events = []
        self.now = 10.0
        self.turns = VoiceTurns(self.schedule, KEY, self.events.append, self.render, lambda: self.now)

    async def render(self, text: str) -> Clip:
        self.assertIn("plus one two zero two five five five zero one two three", text)
        return Clip(b"fixture audio", 2.0)

    def say(self, text: str) -> None:
        self.turns.speech_started(0.0)
        self.turns.final_turn(text)

    async def prepare(self, action: str = "prepare_booking", args: dict | None = None) -> str:
        result = await self.turns.invoke(action, ARGS if args is None else args)
        self.assertEqual(result["status"], "awaiting_spoken_confirmation")
        return self.events[-1]["id"]

    def play(self, token: str) -> None:
        self.assertEqual(self.turns.fetch(token), b"fixture audio")
        self.assertIsNone(self.turns.fetch(token))
        self.now += 2.1
        self.turns.playback_ended(token)

    async def test_readback_then_booking_and_cancellation_in_one_call(self) -> None:
        self.say(SPOKEN)
        slots = await self.turns.invoke(
            "check_doctor_availability", {"doctor_name": "Asha Rao", "date": "tomorrow"}
        )
        self.assertEqual(len(slots["options"]), 4)
        self.play(await self.prepare())
        self.assertIsNone(self.turns.eligible)
        self.now += 0.5
        self.say("Yes, that's correct.")
        self.assertEqual(self.turns.eligible, "book_appointment")
        booked = await self.turns.invoke("book_appointment", ARGS)
        self.assertEqual(booked["status"], "booked")
        repeated = await self.turns.invoke("book_appointment", ARGS)
        self.assertEqual(repeated["appointment_id"], booked["appointment_id"])
        self.assertEqual(len([e for e in self.events if e["type"] == "receipt"]), 1)
        after = await self.turns.invoke(
            "check_doctor_availability", {"doctor_name": "Asha Rao", "date": "tomorrow"}
        )
        self.assertEqual(len(after["options"]), 3)
        details = dict(
            phone_number=ARGS["phone_number"],
            appointment_id_or_details={"reference": booked["appointment_id"]},
        )
        self.say("Please cancel that visit.")
        self.assertEqual(
            (await self.turns.invoke("cancel_appointment", details))["status"], "confirmation_required"
        )
        self.play(await self.prepare("prepare_cancellation", details))
        self.say("I confirm.")
        self.assertEqual((await self.turns.invoke("cancel_appointment", details))["status"], "cancelled")
        final = await self.turns.invoke(
            "check_doctor_availability", {"doctor_name": "Asha Rao", "date": "tomorrow"}
        )
        self.assertEqual(len(final["options"]), 4)
        self.assertNotIn(ARGS["phone_number"], json.dumps(self.schedule.snapshot()))

    async def test_early_ack_and_interruptions_cannot_confirm(self) -> None:
        self.say(SPOKEN)
        token = await self.prepare()
        self.turns.fetch(token)
        self.turns.playback_ended(token)
        self.say("Yes.")
        self.assertIsNone(self.turns.eligible)
        token = await self.prepare()
        self.turns.fetch(token)
        self.now += 1
        self.turns.speech_started(0.15)
        self.now += 2
        self.turns.playback_ended(token)
        self.turns.final_turn("Yes.")
        self.assertIsNone(self.turns.eligible)
        self.play(await self.prepare())
        self.now += 0.05
        self.turns.speech_started(0.15)
        self.turns.final_turn("Yes.")
        self.assertIsNone(self.turns.eligible)
        self.assertEqual(self.schedule.snapshot()["appointments"], [])

    async def test_caller_number_and_bound_details(self) -> None:
        self.assertEqual((await self.turns.invoke("prepare_booking", ARGS))["status"], "need_spoken_number")
        self.say(SPOKEN)
        self.play(await self.prepare())
        self.say("Yes but change the time.")
        self.assertIsNone(self.turns.eligible)
        self.play(await self.prepare())
        self.say("Yes.")
        result = await self.turns.invoke("book_appointment", {**ARGS, "time_slot": "09:30"})
        self.assertEqual(result["status"], "confirmation_required")
        self.assertIsNone(self.turns.eligible)
        self.say("Wrong number. My number is +1 202 555 0142.")
        self.assertEqual((await self.turns.invoke("prepare_booking", ARGS))["status"], "need_spoken_number")
        self.assertEqual(self.schedule.snapshot()["appointments"], [])

    async def test_stale_playback_and_synthetic_confirmation_are_rejected(self) -> None:
        self.say(SPOKEN)
        old = await self.prepare()
        current = await self.prepare()
        self.assertIsNone(self.turns.fetch(old))
        self.turns.playback_ended(old)
        self.play(current)
        self.turns.final_turn("Yes.")
        self.assertIsNone(self.turns.eligible)
        self.assertEqual(
            {s.name for s in tool_schemas(None)},
            {"check_doctor_availability", "prepare_booking", "prepare_cancellation"},
        )
        self.turns.close()
        self.assertIsNone(self.turns.fetch(current))
        self.assertEqual((await self.turns.invoke("book_appointment", ARGS))["status"], "turn_changed")

    async def test_retry_after_sqlite_contention(self) -> None:
        self.say(SPOKEN)
        self.play(await self.prepare())
        self.say("Yes.")
        with patch.object(self.schedule, "book", side_effect=ClinicError("clinic_busy", "Retry")):
            self.assertEqual((await self.turns.invoke("book_appointment", ARGS))["status"], "clinic_busy")
        self.assertEqual((await self.turns.invoke("book_appointment", ARGS))["status"], "booked")

    async def test_interruption_during_synthesis_discards_old_prompt(self) -> None:
        started, release = asyncio.Event(), asyncio.Event()

        async def slow(text: str) -> Clip:
            started.set()
            await release.wait()
            return await self.render(text)

        self.turns.render = slow
        self.say(SPOKEN)
        pending = asyncio.create_task(self.turns.invoke("prepare_booking", ARGS))
        await started.wait()
        self.say("No, wait.")
        release.set()
        self.assertEqual((await pending)["status"], "turn_changed")
        self.assertIsNone(self.turns.draft)

    async def test_installed_provider_constructors_and_google_tool_declarations(self) -> None:
        config = Config("offline-fixture", "offline-fixture", "fixtureVoice", KEY)
        # Offline constructor testing must be independent of the CI host's proxy configuration.
        proxy_names = ("all_proxy", "http_proxy", "https_proxy")
        with patch.dict(os.environ, {key: "" for name in proxy_names for key in (name, name.upper())}):
            services = provider_services(config, self.turns)
        try:
            for eligible in (None, "book_appointment", "cancel_appointment"):
                context = LLMContext(tools=tool_schemas(eligible))
                adapter = services.llm.get_llm_adapter()
                converted = GenerateContentConfig(tools=adapter.to_provider_tools_format(context.tools))
                names = [fn.name for fn in converted.tools[0].function_declarations]
                self.assertIn("check_doctor_availability", names)
                writes = set(names) & {"book_appointment", "cancel_appointment"}
                self.assertEqual(writes, {eligible} if eligible else set())
        finally:
            await asyncio.gather(services.stt.cleanup(), services.llm.cleanup(), services.tts.cleanup())

    def test_distinct_spoken_candidates_are_preserved(self) -> None:
        self.assertEqual(heard_numbers(SPOKEN), {"+12025550123"})
        self.assertEqual(
            heard_numbers("+1 202 555 0123 or +1 202 555 0142"), {"+12025550123", "+12025550142"}
        )

    def test_mp3_duration_matches_delivered_wav(self) -> None:
        encoded = io.BytesIO()
        with av.open(encoded, mode="w", format="mp3") as stream:
            track = stream.add_stream("libmp3lame", rate=24000)
            track.layout = "mono"
            for _ in range(25):
                audio = av.AudioFrame.from_ndarray(
                    np.zeros((1, 960), dtype=np.int16), format="s16", layout="mono"
                )
                audio.sample_rate = 24000
                for packet in track.encode(audio):
                    stream.mux(packet)
            for packet in track.encode():
                stream.mux(packet)
        clip = decode_mp3(encoded.getvalue())
        with wave.open(io.BytesIO(clip.audio)) as wav:
            self.assertEqual(wav.getnchannels(), 1)
            self.assertEqual(wav.getframerate(), 24000)
            self.assertEqual(wav.getnframes() / wav.getframerate(), clip.seconds)
            self.assertAlmostEqual(clip.seconds, 1.0, places=1)


class SessionTests(unittest.TestCase):
    def test_call_admission_is_origin_bound_and_token_scoped(self) -> None:
        cfg = Config("local-fixture", "local-fixture", "fixtureVoice", KEY)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "clinic.sqlite3"
            seed_database(path, DAY)
            with TestClient(create_app(cfg, path)) as client:
                self.assertEqual(client.get("/api/health").json(), {"status": "ready"})
                self.assertEqual(client.get("/voice-check").status_code, 200)
                self.assertEqual(client.post("/api/voice/start").status_code, 403)
                origin = {"Origin": cfg.origin}
                first = client.post("/api/voice/start", headers=origin).json()
                second = client.post("/api/voice/start", headers=origin).json()
                self.assertNotEqual(first["token"], second["token"])
                self.assertEqual(first["iceServers"], [])
                self.assertEqual(client.post("/api/voice/start", headers=origin).status_code, 429)
                auth = {**origin, "Authorization": "Bearer " + first["token"]}
                self.assertEqual(client.post("/api/voice/offer", json={}, headers=auth).status_code, 422)
                self.assertEqual(
                    client.post("/api/voice/readback", json={"id": "unused"}, headers=auth).status_code, 409
                )
                self.assertEqual(client.post("/api/voice/end", headers=auth).status_code, 204)
                self.assertEqual(client.post("/api/voice/end", headers=auth).status_code, 401)
