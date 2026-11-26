"""Verify the release lock, media imports and offline Silero inference."""

from __future__ import annotations

import asyncio
import platform
import re
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADState

from .pipeline import tool_schemas


async def check() -> None:
    systems = {"win32": "windows", "linux": "linux"}
    if (
        sys.version_info[:2] != (3, 14)
        or sys.platform not in systems
        or platform.machine().lower() not in {"amd64", "x86_64"}
    ):
        raise RuntimeError(
            "The supplied release locks target 64-bit x86 Windows and Linux with CPython 3.14."
        )
    lock = Path(__file__).with_name(f"{systems[sys.platform]}.lock")
    pins = re.findall(r"^([\w.-]+)==([^\s;]+)", lock.read_text(encoding="utf-8"), re.MULTILINE)
    if not pins:
        raise RuntimeError("Voice dependency lock is empty.")
    for name, required in pins:
        try:
            actual = version(name)
        except PackageNotFoundError:
            raise RuntimeError(f"Missing pinned dependency {name}.") from None
        if actual != required:
            raise RuntimeError(f"Install the release lock. {name} requires {required}, found {actual}.")
    vad = SileroVADAnalyzer(sample_rate=16000)
    try:
        vad.set_sample_rate(16000)
        state = await vad.analyze_audio(bytes(vad.num_frames_required() * 2))
        if state != VADState.QUIET:
            raise RuntimeError("Silero returned an unexpected state for silence.")
    finally:
        await vad.cleanup()
    if len(tool_schemas(None)) != 3:
        raise RuntimeError("Unexpected tool schema before caller confirmation.")
    print(f"Voice dependencies ready. Verified {len(pins)} pins, provider imports and Silero inference.")


if __name__ == "__main__":
    asyncio.run(check())
