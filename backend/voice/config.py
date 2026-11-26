"""Server-only configuration and expiring TURN credentials."""

from __future__ import annotations

import base64
import getpass
import hashlib
import hmac
import os
import re
import secrets
import time
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[2] / ".env.voice"
STT_MODEL = "scribe_v2_realtime"
TTS_MODEL = "eleven_flash_v2_5"
GEMINI_MODEL = "gemini-3.5-flash-lite"


@dataclass(frozen=True)
class Config:
    eleven: str = field(repr=False)
    google: str = field(repr=False)
    voice: str
    phone_key: bytes = field(repr=False)
    origin: str = "http://127.0.0.1:8000"
    model: str = GEMINI_MODEL
    turn_urls: tuple[str, ...] = ()
    turn_secret: str = field(default="", repr=False)

    @classmethod
    def load(cls) -> Config:
        values = {**dotenv_values(ENV_FILE, interpolate=False), **os.environ}

        def read(name: str, default: str = "") -> str:
            return (values.get(name) or default).strip()

        for name in ("ELEVENLABS_API_KEY", "GOOGLE_API_KEY", "ELEVENLABS_VOICE_ID", "CLINIC_PHONE_KEY"):
            if not read(name):
                raise ValueError(f"Missing {name}. Configure the voice server locally.")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", read("CLINIC_PHONE_KEY")):
            raise ValueError("CLINIC_PHONE_KEY must encode exactly 32 bytes in hexadecimal.")
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", read("ELEVENLABS_VOICE_ID")):
            raise ValueError("Invalid ElevenLabs voice ID.")
        origin = read("VOICE_ORIGIN", "http://127.0.0.1:8000").rstrip("/")
        u = urlsplit(origin)
        if not u.hostname or u.path or u.username or u.password or u.query or u.fragment:
            raise ValueError("VOICE_ORIGIN must be a single origin.")
        local = u.hostname in ("localhost", "127.0.0.1", "::1")
        urls = tuple(x.strip() for x in read("TURN_URLS").split(",") if x.strip())
        if u.scheme != "https" and not (local and u.scheme == "http"):
            raise ValueError("Use HTTPS for public microphone access.")
        if not local and not urls:
            raise ValueError("Set TURN_URLS for a public deployment.")
        if urls and (
            not read("TURN_SHARED_SECRET") or not all(re.fullmatch(r"turns?:[^\s/@#]+", x) for x in urls)
        ):
            raise ValueError("TURN requires relay URLs and a server-side shared secret.")
        return cls(
            read("ELEVENLABS_API_KEY"),
            read("GOOGLE_API_KEY"),
            read("ELEVENLABS_VOICE_ID"),
            bytes.fromhex(read("CLINIC_PHONE_KEY")),
            origin,
            read("GEMINI_MODEL", GEMINI_MODEL),
            urls,
            read("TURN_SHARED_SECRET"),
        )

    def ice(self) -> list[dict]:
        if not self.turn_urls:
            return []
        user = f"{int(time.time()) + 900}:{secrets.token_hex(8)}"
        credential = base64.b64encode(
            hmac.digest(self.turn_secret.encode(), user.encode(), hashlib.sha1)
        ).decode()
        return [{"urls": list(self.turn_urls), "username": user, "credential": credential}]


def configure() -> None:
    if ENV_FILE.exists():
        raise SystemExit("A .env.voice file already exists. Edit it locally to keep the existing phone key.")
    values = {}
    for name in ("GOOGLE_API_KEY", "ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID"):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                val = getpass.getpass(f"{name} (hidden): ").strip()
        except getpass.GetPassWarning:
            raise SystemExit(
                "Hidden input is unavailable. Run setup in a Windows Terminal PowerShell tab."
            ) from None
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", val):
            raise SystemExit(f"Invalid {name}; configuration was not written.")
        if name == "ELEVENLABS_VOICE_ID" and not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", val):
            raise SystemExit("Invalid ElevenLabs voice ID. Configuration was not written.")
        values[name] = val
    values["CLINIC_PHONE_KEY"] = secrets.token_hex(32)
    fd = os.open(ENV_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.writelines(f"{k}={v}\n" for k, v in values.items())
    print("Saved local voice configuration.")


if __name__ == "__main__":
    configure()
