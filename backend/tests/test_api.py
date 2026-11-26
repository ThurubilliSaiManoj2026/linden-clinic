"""Exercise HTTP and persistent SSE with a real loopback server and independent SQLite connections."""

from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from http.client import HTTPConnection, HTTPResponse
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import uvicorn

from backend.clinic.api import create_app
from backend.clinic.bootstrap import seed_database
from backend.clinic.inputs import Result, local_epoch
from backend.clinic.schedule import Schedule
from backend.clinic.tools import CallTools

DAY = date(2026, 11, 25)
ARGS = ("+12025550123", "Dr Asha Rao", "2026-11-25", "09:00", "Demo Guest")


class LiveApiTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "clinic.sqlite3"
        seed_database(path, DAY)

        def clock() -> float:
            return local_epoch(DAY, "08:00")

        self.tools = CallTools(Schedule(path, clock), bytes(range(32)))
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        config = uvicorn.Config(
            create_app(path, clock),
            host="127.0.0.1",
            port=self.port,
            ws="none",
            log_level="error",
            access_log=False,
            lifespan="on",
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [sock]}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        deadline = time.monotonic() + 10
        while not self.server.started:
            if not self.thread.is_alive() or time.monotonic() > deadline:
                self.fail("The loopback API did not start")
            time.sleep(0.01)

    def stop_server(self) -> None:
        self.server.should_exit = True
        self.thread.join(8)
        self.assertFalse(self.thread.is_alive())

    @contextmanager
    def request(
        self, path: str, method: str = "GET", headers: dict[str, str] | None = None
    ) -> Iterator[HTTPResponse]:
        conn = HTTPConnection("127.0.0.1", self.port, timeout=6)
        try:
            conn.request(method, path, headers=headers or {})
            with conn.getresponse() as response:
                yield response
        finally:
            conn.close()

    def get_json(self, path: str) -> Result:
        with self.request(path) as response:
            self.assertEqual(response.status, 200)
            return json.loads(response.read())

    def read_event(self, response: HTTPResponse) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        while True:
            raw = response.readline()
            self.assertTrue(raw, "Event stream ended before a complete event")
            line = raw.decode().rstrip("\r\n")
            if not line:
                if "data" in fields:
                    return fields
                continue
            if line.startswith(("id: ", "event: ", "data: ")):
                key, value = line.split(": ", 1)
                fields[key] = json.loads(value) if key == "data" else value

    def complete_readback(self, challenge: Result) -> None:
        token = challenge["challenge_id"]
        self.tools.readback_played(token)
        self.assertTrue(self.tools.verbal_response(token, "yes", is_final=True))

    def test_read_routes_and_validation(self) -> None:
        self.assertEqual(self.get_json("/api/health"), {"status": "ready"})
        snapshot = self.get_json("/api/schedule")
        self.assertEqual(
            (len(snapshot["doctors"]), len(snapshot["available_slots"]), len(snapshot["appointments"])),
            (4, 192, 0),
        )
        query = urlencode({"doctor_name": "Dr. Asha Rao", "date": "tomorrow", "specialty": "Cardiology"})
        found = self.get_json("/api/availability?" + query)
        self.assertEqual(len(found["options"]), 4)
        for path in ("/api/availability?date=2026-02-31", "/api/events", "/api/events?cursor=invalid"):
            with self.request(path) as response:
                self.assertEqual(response.status, 422)
        with self.request("/api/schedule", "POST") as response:
            self.assertEqual(response.status, 405)

    def test_dashboard_sees_live_booking_cancel_and_reconnect_without_identity_fields(self) -> None:
        snapshot = self.get_json("/api/schedule")
        url = "/api/events?" + urlencode({"cursor": snapshot["cursor"]})
        with self.request(url) as stream:
            self.assertIn("text/event-stream", stream.getheader("Content-Type", ""))
            self.assertEqual(stream.getheader("X-Accel-Buffering"), "no")
            self.complete_readback(self.tools.prepare_booking(*ARGS))
            booked = self.tools.book_appointment(*ARGS)
            self.assertEqual(booked["status"], "booked")
            event = self.read_event(stream)
            self.assertEqual(event["event"], "schedule")
            self.assertEqual(
                event["data"], {"kind": "booked", "sequence": 193, "slot_id": booked["slot"]["slot_id"]}
            )
        updated = self.get_json("/api/schedule")
        self.assertEqual(len(updated["available_slots"]), 191)
        self.assertEqual(updated["appointments"], [booked["slot"]])
        serialized = json.dumps([updated, event])
        for secret in (*ARGS[:1], ARGS[-1], booked["appointment_id"], "phone_digest", "patient_name"):
            self.assertNotIn(secret, serialized)
        self.complete_readback(self.tools.prepare_cancellation(ARGS[0], booked["appointment_id"]))
        self.assertEqual(
            self.tools.cancel_appointment(ARGS[0], booked["appointment_id"])["status"], "cancelled"
        )
        # The browser reconnects to its old URL and sends a fresher Last-Event-ID header.
        with self.request(url, headers={"Last-Event-ID": event["id"]}) as stream:
            recovered = self.read_event(stream)
            self.assertEqual(recovered["data"]["kind"], "cancelled")
            self.assertEqual(recovered["data"]["sequence"], 194)
        final = self.get_json("/api/schedule")
        self.assertEqual((len(final["available_slots"]), final["appointments"]), (192, []))

    def test_reset_on_restart_or_future_cursor(self) -> None:
        snapshot = self.get_json("/api/schedule")
        epoch = snapshot["cursor"].split(":")[0]
        for cursor in ("0" * 24 + ":192", epoch + ":9000"):
            with self.request("/api/events?" + urlencode({"cursor": cursor})) as stream:
                event = self.read_event(stream)
                self.assertEqual(event["event"], "reset")
                self.assertEqual(event["id"], snapshot["cursor"])
