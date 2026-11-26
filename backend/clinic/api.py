"""Same-origin, read-only HTTP interface to the shared clinic schedule."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import sqlite3
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import timedelta
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .bootstrap import seed_database
from .inputs import ClinicError, Result, local_epoch
from .schedule import Clock, Schedule

LOG = logging.getLogger(__name__)
DEFAULT_DB = Path(__file__).resolve().parents[2] / "var" / "clinic.sqlite3"
CURSOR = re.compile(r"([a-f0-9]{24}):(0|[1-9][0-9]{0,18})")
INT64_MAX = (1 << 63) - 1


def decode_cursor(value: str | None) -> tuple[str, int]:
    match = CURSOR.fullmatch(value or "")
    if not match or int(match[2]) > INT64_MAX:
        raise HTTPException(422, "Supply the cursor returned by GET /api/schedule.")
    return match[1], int(match[2])


def event_line(epoch: str, revision: int, event: str, payload: Result) -> str:
    data = json.dumps(payload, separators=(",", ":"), allow_nan=False)
    return f"id: {epoch}:{revision}\nevent: {event}\ndata: {data}\n\n"


async def event_stream(
    request: Request, schedule: Schedule, epoch: str, client_epoch: str, after: int
) -> AsyncIterator[str]:
    yield "retry: 1500\n: connected\n\n"
    last_send = time.monotonic()
    while not await request.is_disconnected():
        try:
            latest, rows = await asyncio.to_thread(schedule.events, after)
        except (ClinicError, sqlite3.Error):
            # Ending the stream lets EventSource retry with its last delivered ID.
            return
        if client_epoch != epoch or after > latest or (rows and rows[0]["sequence"] != after + 1):
            yield event_line(epoch, latest, "reset", {"reason": "snapshot_required"})
            return
        for row in rows:
            after = row["sequence"]
            yield event_line(epoch, after, "schedule", row)
        if rows:
            last_send = time.monotonic()
            if len(rows) == 128:
                continue
        elif time.monotonic() - last_send >= 15:
            yield ": keep-alive\n\n"
            last_send = time.monotonic()
        await asyncio.sleep(0.5)


async def refresh_schedule(path: Path, schedule: Schedule) -> None:
    while True:
        midnight = local_epoch(schedule.today() + timedelta(days=1))
        await asyncio.sleep(max(1, midnight - schedule.clock()))
        while True:
            try:
                await asyncio.to_thread(seed_database, path, schedule.today())
                break
            except (OSError, ValueError, sqlite3.Error, RuntimeError):
                LOG.exception("Could not extend clinic schedule")
                await asyncio.sleep(30)


def create_app(db: Path | None = None, clock: Clock = time.time) -> FastAPI:
    path = db if db is not None else Path(os.environ.get("CLINIC_DB_PATH", str(DEFAULT_DB)))
    schedule = Schedule(path, clock)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await asyncio.to_thread(seed_database, path, schedule.today())
        app.state.epoch = secrets.token_hex(12)
        task = asyncio.create_task(refresh_schedule(path, schedule))
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Voice Clinic", version="0.2.0", lifespan=lifespan)

    @app.exception_handler(ClinicError)
    async def clinic_error(_: Request, exc: ClinicError) -> JSONResponse:
        status = 503 if exc.code in {"clinic_busy", "database_unavailable"} else 422
        return JSONResponse(exc.result(), status_code=status, headers={"Cache-Control": "no-store"})

    @app.get("/api/health")
    def health() -> Result:
        with schedule.transaction():
            return {"status": "ready"}

    @app.get("/api/availability")
    def availability(
        doctor_name: Annotated[str | None, Query(max_length=100)] = None,
        specialty: Annotated[str | None, Query(max_length=80)] = None,
        date: Annotated[str | None, Query(max_length=10)] = None,
    ) -> JSONResponse:
        result = schedule.availability(doctor_name, specialty, date)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.get("/api/schedule")
    def snapshot(request: Request) -> JSONResponse:
        result = schedule.snapshot()
        result["cursor"] = f"{request.app.state.epoch}:{result['revision']}"
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.get("/api/events", response_class=StreamingResponse)
    async def events(
        request: Request,
        cursor: Annotated[str | None, Query(max_length=44)] = None,
        last_event_id: Annotated[str | None, Header(alias="Last-Event-ID", max_length=44)] = None,
    ) -> StreamingResponse:
        epoch, after = decode_cursor(last_event_id if last_event_id is not None else cursor)
        stream = event_stream(request, schedule, request.app.state.epoch, epoch, after)
        return StreamingResponse(
            stream,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    return app
