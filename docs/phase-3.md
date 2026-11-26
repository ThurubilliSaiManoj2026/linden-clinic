# Phase 3 · First browser voice call

Start in the same Windows Git Bash project terminal where the Phase 2 tests passed. Use headphones and a fictional name and number for the voice check.

## 1. Add the voice files

If Uvicorn is running in this terminal, press **Ctrl+C** once. Save `voice-clinic-phase-3-update.zip` in Downloads, then run these two commands in the existing `voice-clinic` directory.

```bash
./.venv/Scripts/python.exe -m zipfile -e "$HOME/Downloads/voice-clinic-phase-3-update.zip" .
ls backend/voice/server.py backend/voice/windows.lock docs/phase-3.md
```

All three paths should appear. This archive adds files alongside the Phase 2 backend. The following checkpoints can be completed separately.

## 2. Install and verify the Windows dependencies

The lock targets 64-bit Windows on x86-64 with the project's CPython 3.14.10. Allow the download to finish before running the checks.

```bash
./.venv/Scripts/python.exe -m pip install --require-hashes --only-binary=:all: --find-links backend/voice/vendor -r backend/voice/windows.lock
./.venv/Scripts/python.exe -m pip check
./.venv/Scripts/python.exe -m backend.voice.preflight
./.venv/Scripts/python.exe -W error -m unittest discover -s backend/tests -v
```

Look for `No broken requirements found.`, then `Voice dependencies ready. Verified 86 pins, provider imports and Silero inference.`, followed by the test suite's `OK`. The tests use temporary databases. A separate Linux x86-64 lock supports the same Python release. The bundled MIT-licensed docopt 0.6.2 wheel satisfies a transitive dependency distributed upstream as source. Both locks pin that wheel by its SHA-256 digest.

## 3. Configure the provider accounts once

In your terminal, run the setup and enter the Gemini API key, ElevenLabs API key and an ElevenLabs voice ID accessible to that account. Input is hidden. The ElevenLabs account needs access to realtime speech recognition and speech synthesis. The Gemini account needs access to the configured model.

```bash
./.venv/Scripts/python.exe -m backend.voice.config
```

If Git Bash reports that hidden input is unavailable, open a PowerShell terminal in the same project and run `.\.venv\Scripts\python.exe -m backend.voice.config`. The server reads the resulting git-ignored `.env.voice` file. Keep its generated `CLINIC_PHONE_KEY` stable across restarts because it identifies the spoken number in the appointment store. Process environment variables take precedence. Keep this file on the server and exclude it from recordings and screenshots.

## 4. Make a live availability request

Run the voice-enabled entry point from Git Bash.

```bash
./.venv/Scripts/python.exe -m uvicorn backend.voice.server:create_app --factory --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000/voice-check** in Chrome or Edge. Select **Start call**, allow microphone access and wait for the greeting. Ask, “Does Dr Asha Rao have any cardiology appointments tomorrow?” Listen for actual times and compare them with the availability API for the same day. The call should show your words, an availability result and the assistant's response. A date without clinic hours should produce a spoken explanation. The reference seed includes four slots on Thursday, November 26, 2026.

If the browser reports a microphone error, check the site's microphone permission and the input selected in Windows. A provider error identifies the service when Pipecat supplies that information. Check the local key, model or voice access and the account's available quota. Select **End call** to release the mic.

## 5. Verify a real confirmed write

1. In the same call, choose an offered time and give the fictional patient name. Speak a complete demo number, for example “plus one, two zero two, five five five, zero one two three.”
2. Interrupt the first read-back midway and say “Wait.” Verify the slot is still available in a second tab. Ask to continue the booking. Wait until the entire new read-back and question have played, then say “Yes, that's correct.”
3. Check for one private appointment reference in the call and one new booked slot in `/api/schedule`. The public schedule should omit the patient's name, number and reference.
4. Ask to cancel that appointment. Confirm the fresh read-back. Check that the same reference is cancelled and that availability returns. End the call and check that the microphone indicator clears.

## Runtime design

SmallWebRTC carries the microphone and normal reply audio. Pipecat's Silero analyzer signals speech boundaries locally. ElevenLabs Scribe uses the stop signal to commit a transcript. A call owns its Gemini conversation and its SQLite tool session. Tool argument validation and confirmation checks sit on the server. The data channel carries private call transcripts, availability results and committed receipts. Phase 2 SSE continues to carry public schedule changes.

| Component | Release or model |
| --- | --- |
| Pipecat and its native ElevenLabs adapters | `pipecat-ai==1.17.0`. The adapters call ElevenLabs directly over WebSocket and the confirmation renderer uses its HTTP speech endpoint. |
| Realtime speech recognition | `ElevenLabsRealtimeSTTService` with `scribe_v2_realtime` and manual commits |
| Language model | `GoogleLLMService`, `google-genai==3.6.1`, default `gemini-3.5-flash-lite`. An explicit `GEMINI_MODEL` setting can select another tool-calling model supported by the account. |
| Speech synthesis | `ElevenLabsTTSService` with `eleven_flash_v2_5` and the configured voice |
| Media runtime | `aiortc==1.16.0`, `av==19.0.2`, `onnxruntime==1.32.0` |

For a write, the server compares the tool's phone argument with the number in the caller's finalized speech. It renders the exact digits as a private clip and measures its duration. The browser acknowledges the end of Web Audio playback. The server accepts that acknowledgement only for the current call and clip, after the minimum playback time. Silero must detect a later caller turn, and that turn's final transcript must explicitly confirm. A changed number, changed appointment details or interrupted read-back requires fresh confirmation. A browser acknowledgement reports software playback. The microphone and acoustic experience need a real call.

## What has been exercised

The offline suite covers the original clinic backend, real provider constructors and Gemini tool definitions, the media confirmation boundary, conflicting arguments, SQLite contention, duplicate requests and session admission. A separate Chromium loopback check used recorded speech and simulated provider responses. It exercised two-way WebRTC audio, Silero turns, transcript display, a real availability query, booking and cancellation, and rejection after an interruption. Running checkpoints 4 and 5 supplies the live account and physical microphone evidence.

The loopback origin works on the developer's laptop. Public hosting needs the exact HTTPS `VOICE_ORIGIN`, `TURN_URLS` for the deployed relay, and its server-side `TURN_SHARED_SECRET`. The server mints expiring relay credentials for each call. Run one application worker with a persistent SQLite volume. The current demo limits calls to two concurrent sessions and five minutes per connected call. A public release also needs an external-network relay test and a spend limit on both provider accounts.

Provider references are the [Pipecat ElevenLabs STT integration](https://docs.pipecat.ai/api-reference/server/services/stt/elevenlabs), the [Gemini model reference](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite) and the [ElevenLabs speech endpoint](https://elevenlabs.io/docs/api-reference/text-to-speech/convert).
