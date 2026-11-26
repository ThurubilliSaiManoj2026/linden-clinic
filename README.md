# Linden Clinic · Voice AI Doctor Appointment Assistant

Call the appointment assistant in your browser, ask when a doctor is free, then book or cancel by speaking. Keep the schedule open in a second tab to watch a slot disappear when booked and return when cancelled. The clinic has four fictional doctors. Times are shown in India Standard Time.

## Run on Windows 11

Use Git Bash in the directory containing this README. The tested runtime is standard x64 **CPython 3.14.10**. Building the frontend from source also uses **Node.js 26.13.1** and its bundled npm. Use a microphone and Chrome or Edge for a live call. The voice account needs a Gemini API key with tool-calling access, an ElevenLabs API key with realtime speech-to-text and text-to-speech access, and an ElevenLabs voice ID accessible to that account.

1. Create the virtual environment and install the complete Windows dependency lock.

   ```bash
   py -3.14 --version
   py -3.14 -m venv .venv
   ./.venv/Scripts/python.exe -m pip install --require-hashes --only-binary=:all: --find-links backend/voice/vendor -r backend/voice/windows.lock
   ./.venv/Scripts/python.exe -m pip check
   ./.venv/Scripts/python.exe -m backend.voice.preflight
   ```

   Preflight loads the provider adapters and runs Silero on a short silent frame. The Windows lock has 86 pins. A small vendored wheel supplies the source-only docopt dependency for binary-only installs.

2. Build the dashboard when starting from Git. The complete submission ZIP also includes a prebuilt dashboard under `frontend/dist`, so ZIP reviewers can proceed directly to step 3.

   ```bash
   node --version
   cd frontend
   npm ci
   npm run build
   cd ..
   ```

3. Configure voice once. Enter the Gemini key, the ElevenLabs key and the voice ID when prompted. Input is hidden. This creates `.env.voice` and generates the phone lookup key. Keep that file with the local database across restarts. The available settings are listed in [.env.example](.env.example).

   ```bash
   ./.venv/Scripts/python.exe -m backend.voice.config
   ```

   For an existing installation with a working `.env.voice`, go directly to step 4. If Git Bash cannot provide hidden input, run `.\.venv\Scripts\python.exe -m backend.voice.config` from PowerShell in the same directory.

4. Start the voice server and the dashboard together.

   ```bash
   ./.venv/Scripts/python.exe -m uvicorn backend.dashboard:create_app --factory --host 127.0.0.1 --port 8000
   ```

   Open [Linden Clinic](http://127.0.0.1:8000/). Leave the terminal running. Select a future slot and click **Start call**, or click **Try call** for an open conversation. Allow the microphone and wait for the greeting. Use a fictional name and number. Press Ctrl+C in the server terminal to stop.

PowerShell uses `.\.venv\Scripts\python.exe`. These commands invoke the environment directly. If PowerShell blocks npm’s script launcher, use `npm.cmd` and `npx.cmd`. In CMD, the same executable is `.venv\Scripts\python.exe`. On Linux x86-64, create the environment with CPython 3.14.10, use `.venv/bin/python` and substitute `backend/voice/linux.lock`. All commands start at the repository root unless a `cd` appears.

## How a call becomes a booking

| Stage | Implementation |
| --- | --- |
| Listen | FastAPI establishes a Pipecat SmallWebRTC session. Silero detects speech boundaries and interruptions. ElevenLabs Scribe `scribe_v2_realtime` produces partial and final transcripts. |
| Choose a tool | Gemini uses `gemini-3.5-flash-lite` by default. The server registers `check_doctor_availability` and prepares a booking or cancellation using the number captured from the caller’s speech. |
| Confirm | The server renders the normalized phone digits with ElevenLabs. The browser plays the private clip and acknowledges completion. The server checks the clip duration and requires a subsequent explicit, final spoken confirmation. An interrupted read-back or changed details require a fresh confirmation. |
| Commit | `book_appointment` and `cancel_appointment` validate the confirmed action and number. SQLite allows one active appointment per slot. A successful commit produces a private receipt and a public schedule event. |
| Respond and update | ElevenLabs `eleven_flash_v2_5` voices replies. The React dashboard uses REST for snapshots and SSE for changes. Other tabs see the doctor and time. The caller sees the transcript and reference inside the call panel. |

The backend uses Pipecat 1.17.0 and google-genai 3.6.1. Pipecat's native ElevenLabs adapters use the provider protocol directly. The release lock therefore needs no separate ElevenLabs Python SDK. The React 19 frontend uses TypeScript, Vite, Tailwind CSS and Web Audio. Fonts and compiled assets are served by FastAPI from the same origin.

## Data and configuration

- The server creates `var/clinic.sqlite3` and seeds a rolling 14-day schedule at startup. Sundays have no consulting hours. Restarting preserves bookings. The `CLINIC_DB_PATH` **process environment variable** selects a different database file.
- Caller identification uses the spoken phone number. SQLite stores a keyed digest for lookup and the fictional patient name privately. Public REST and SSE exclude the phone number, patient name and appointment reference. Speech and conversation content are processed by the configured providers.
- `GEMINI_MODEL` can override the default with an account-accessible tool-calling model. Process environment variables override settings in `.env.voice`.
- The local run uses the exact origin `http://127.0.0.1:8000`. For a hosted demo, configure the public HTTPS origin, TURN relay and shared secret, one server worker, persistent local storage and unbuffered SSE. A caller who knows a number can repeat it. This identity design is for a fictional scheduling demo. External-network relay operation requires a separate deployment test. See the [architecture notes](docs/architecture.md).

## Verify the release

From the repository root, run the backend tests independently of provider keys. For frontend checks, use Node 26.13.1. The browser test starts a separate local server using a temporary database.

```bash
./.venv/Scripts/python.exe -W error -m unittest discover -s backend/tests -v
cd frontend
npm ci
npm test
npm run build
npx playwright install chromium
npm run test:e2e
```

The browser test drives the call interface and watches a second tab through booking and cancellation. It substitutes provider responses and generated audio, so it can run without billing an account. [Verification results](docs/verification.md) · [Three-minute demo script](docs/demo.md) · [Submission form wording](docs/submission.md)

## Repository guide

| Path | Purpose |
| --- | --- |
| `backend/clinic/` | Roster, SQLite schema, scheduling rules, REST and SSE |
| `backend/voice/` | WebRTC signaling, Pipecat pipeline, provider settings and spoken confirmation |
| `backend/dashboard.py` | Application entry point and production frontend assets |
| `backend/tests/` | Database, API, voice, concurrency and browser test fixtures |
| `frontend/src/` | Doctor schedule, live bookings, call drawer, transcript and waveform |
| `frontend/tests/` | Browser coverage and confirmation playback regressions |
| `docs/` | Architecture, build checkpoints, verification and recording notes |

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Hidden prompt appears blank | Paste once and press Enter. The prompt intentionally hides the characters. |
| Dashboard build is missing | Run `npm ci` and `npm run build` inside `frontend`, then restart the dashboard factory. |
| Voice start returns 403 | Open the address matching `VOICE_ORIGIN`, including scheme, hostname and port. |
| Microphone is denied | Allow microphone access for that origin in the browser and check the Windows input device. |
| Schedule loads but the provider reports an error | Check the configured model, voice ID, key permissions and available account quota. The health endpoint checks database readiness. |
| Port 8000 is in use | Stop the previous clinic server in its terminal with Ctrl+C, then start the dashboard factory. |
