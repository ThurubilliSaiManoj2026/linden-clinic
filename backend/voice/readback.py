"""Render the exact confirmation prompt and measure its media duration independently."""

from __future__ import annotations

import asyncio
import io
import wave
from dataclasses import dataclass, field

import aiohttp
import av

from .config import TTS_MODEL, Config


@dataclass(frozen=True)
class Clip:
    audio: bytes = field(repr=False)
    seconds: float


def decode_mp3(data: bytes) -> Clip:
    sample_rate = 24000
    output = io.BytesIO()
    count = 0
    with av.open(io.BytesIO(data), format="mp3") as source, wave.open(output, "wb") as target:
        target.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)
        for frame in source.decode(audio=0):
            for pcm in resampler.resample(frame):
                count += pcm.samples
                if count > 40 * sample_rate:
                    raise ValueError("Confirmation audio exceeded its duration budget.")
                target.writeframesraw(pcm.to_ndarray().astype("<i2", copy=False).tobytes())
        for pcm in resampler.resample(None):
            count += pcm.samples
            target.writeframesraw(pcm.to_ndarray().astype("<i2", copy=False).tobytes())
    if count < sample_rate // 2:
        raise ValueError("Empty confirmation audio.")
    return Clip(output.getvalue(), count / sample_rate)


async def synthesize(config: Config, session: aiohttp.ClientSession, text: str) -> Clip:
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{config.voice}"
    async with session.post(
        url,
        params={"output_format": "mp3_44100_128"},
        json={"text": text, "model_id": TTS_MODEL},
        headers={"xi-api-key": config.eleven},
        allow_redirects=False,
        timeout=aiohttp.ClientTimeout(total=18),
    ) as response:
        if response.status != 200:
            raise RuntimeError(f"Read-back synthesis failed (HTTP {response.status}).")
        data = bytearray()
        async for chunk in response.content.iter_chunked(8192):
            data.extend(chunk)
            if len(data) > 800_000:
                raise ValueError("Oversized confirmation audio.")
    return await asyncio.to_thread(decode_mp3, bytes(data))
