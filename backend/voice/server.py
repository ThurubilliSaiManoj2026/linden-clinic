"""Serve the browser media check and the Phase 2 API on one origin."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

import aiohttp
from backend.clinic.api import DEFAULT_DB
from backend.clinic.api import create_app as schedule_app
from backend.clinic.schedule import Schedule
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from loguru import logger
from pipecat.transports.smallwebrtc.connection import IceServer, SmallWebRTCConnection

from .config import Config
from .pipeline import run_call
from .readback import synthesize
from .turns import VoiceTurns

import utils.transport
import utils.session
WEB = Path(__file__).with_name("web")
Bot = Callable[[Config, SmallWebRTCConnection, VoiceTurns], Awaitable[None]]


@dataclass
class Session:
    token: str = field(repr=False)
    ice: list[dict] = field(repr=False)
    peer: SmallWebRTCConnection | None = None
    turns: VoiceTurns | None = None
    job: asyncio.Task | None = None
    expiry: asyncio.TimerHandle | None = None


async def body(request: Request, limit: int) -> dict:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, "Request exceeds call signaling limit.")
        data.extend(chunk)
    try:
        result = json.loads(data)
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(422, "Invalid signaling JSON.") from None
    if not isinstance(result, dict):
        raise HTTPException(422, "Expected a JSON object.")
    return result


def create_app(config: Config | None = None, db: Path | None = None, bot: Bot = run_call) -> FastAPI:
    cfg = config or Config.load()
    path = db or Path(os.environ.get("CLINIC_DB_PATH", str(DEFAULT_DB)))
    app = schedule_app(path)
    calls: dict[str, Session] = {}
    admissions: deque[tuple[float, str]] = deque()
    schedule = Schedule(path)
    # Provider libraries can include transcripts and tool arguments in debug messages.
    logger.disable("pipecat")

    async def end(call: Session) -> None:
        if calls.pop(call.token, None) is None:
            return
        if call.expiry:
            call.expiry.cancel()
        if call.turns:
            call.turns.close()
        if call.job and call.job is not asyncio.current_task() and not call.job.done():
            call.job.cancel()
            await asyncio.gather(call.job, return_exceptions=True)
        if call.peer and call.peer.pc.connectionState != "closed":
            await call.peer.disconnect()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with aiohttp.ClientSession() as http:
            app.state.voice_http = http
            try:
                yield
            finally:
                await asyncio.gather(*(end(c) for c in list(calls.values())))

    router = APIRouter(lifespan=lifespan)

    def origin(request: Request) -> None:
        if request.headers.get("origin") != cfg.origin:
            raise HTTPException(403, "Open the call from the configured clinic origin.")

    def session(request: Request) -> Session:
        origin(request)
        header = request.headers.get("authorization", "")
        call = calls.get(header[7:]) if header.startswith("Bearer ") else None
        if call is None:
            raise HTTPException(401, "Call expired. Start a new call.")
        return call

    async def serve(call: Session, connected: asyncio.Event) -> None:
        try:
            async with asyncio.timeout(25):
                await connected.wait()
            if call.peer is None or call.turns is None:
                return
            async with asyncio.timeout(300):
                await bot(cfg, call.peer, call.turns)
        except Exception:
            if call.peer:
                call.peer.send_app_message(
                    {"type": "error", "text": "Call ended. Check the connection and provider settings."}
                )
        finally:
            await end(call)

    @router.post("/api/voice/start")
    async def start(request: Request) -> JSONResponse:
        origin(request)
        now = time.monotonic()
        source = request.client.host if request.client else "unknown"
        while admissions and admissions[0][0] < now - 300:
            admissions.popleft()
        if len(calls) >= 2 or len(admissions) >= 10 or sum(ip == source for _, ip in admissions) >= 5:
            raise HTTPException(429, "The voice demo is busy. Try again shortly.")
        admissions.append((now, source))
        call = Session(secrets.token_urlsafe(32), cfg.ice())
        calls[call.token] = call
        call.expiry = asyncio.get_running_loop().call_later(45, lambda: asyncio.create_task(end(call)))
        return JSONResponse(
            {"token": call.token, "iceServers": call.ice}, headers={"Cache-Control": "no-store"}
        )

    @router.post("/api/voice/offer")
    async def offer(request: Request) -> JSONResponse:
        call = session(request)
        payload = await body(request, 64_000)
        sdp = payload.get("sdp")
        if payload.get("type") != "offer" or not isinstance(sdp, str) or not sdp.startswith("v=0"):
            raise HTTPException(422, "Invalid WebRTC offer.")
        media = [line.split(" ", 1)[0] for line in sdp.splitlines() if line.startswith("m=")]
        if media != ["m=audio", "m=application"]:
            raise HTTPException(422, "Expected one audio track followed by one control channel.")
        if calls.get(call.token) is not call or call.peer is not None:
            raise HTTPException(409, "Create a fresh call for a new offer.")
        peer = SmallWebRTCConnection(ice_servers=[IceServer(**i) for i in call.ice])
        call.peer = peer
        connected = asyncio.Event()

        @peer.pc.on("connectionstatechange")
        def state() -> None:
            if peer.pc.connectionState == "connected":
                connected.set()
            elif peer.pc.connectionState in {"failed", "closed"} and calls.get(call.token) is call:
                asyncio.create_task(end(call))

        try:
            async with asyncio.timeout(20):
                await peer.initialize(sdp=sdp, type="offer")
            if calls.get(call.token) is not call:
                raise HTTPException(410, "The call was closed.")
            call.turns = VoiceTurns(
                schedule, cfg.phone_key, peer.send_app_message, partial(synthesize, cfg, app.state.voice_http)
            )
            call.job = asyncio.create_task(serve(call, connected))
            if call.expiry:
                call.expiry.cancel()
            return JSONResponse(peer.get_answer(), headers={"Cache-Control": "no-store"})
        except BaseException as exc:
            await end(call)
            if isinstance(exc, (asyncio.CancelledError, HTTPException)):
                raise
            raise HTTPException(422, "Could not negotiate audio. Start a fresh call.") from None

    @router.post("/api/voice/readback")
    async def readback(request: Request) -> Response:
        call = session(request)
        payload = await body(request, 256)
        audio = call.turns.fetch(payload.get("id", "")) if call.turns else None
        if audio is None:
            raise HTTPException(409, "The confirmation has expired.")
        return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @router.post("/api/voice/end", status_code=204)
    async def finish(request: Request) -> Response:
        await end(session(request))
        return Response(status_code=204)

    @router.get("/voice-check", include_in_schema=False)
    async def page() -> FileResponse:
        return FileResponse(
            WEB / "check.html",
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; media-src 'self' blob:; frame-ancestors 'none'",
            },
        )

    @router.get("/voice-check.js", include_in_schema=False)
    async def client() -> FileResponse:
        return FileResponse(WEB / "check.js", media_type="text/javascript")

    @router.get("/session.js", include_in_schema=False)
    async def media_session() -> FileResponse:
        return FileResponse(WEB / "session.js", media_type="text/javascript")

    @router.get("/voice-check.css", include_in_schema=False)
    async def style() -> FileResponse:
        return FileResponse(WEB / "check.css", media_type="text/css")

    app.include_router(router)
    return app
