# How Linden Clinic handles a call

## One browser session

FastAPI serves the built React application, REST, SSE and WebRTC signaling on one origin. Starting a call creates an expiring session token. The browser submits an SDP offer for one audio track and one data channel. Each connected peer gets its own Pipecat worker, Gemini conversation and confirmation state. The session token controls the audio connection. Appointment lookup uses the number the caller says aloud.

Silero detects speech starts and stops. ElevenLabs Scribe transcribes the microphone stream. The Gemini adapter exposes the availability and preparation tools, then adds the eligible write tool when a confirmation is accepted. ElevenLabs voices the response. Interim transcripts, finalized turns and receipts travel over the peer’s private data channel. The React waveform samples audio through a Web Audio analyser. Mute toggles the microphone track and hang-up releases it.

## The spoken confirmation boundary

1. A finalized caller utterance supplies a phone number. The model's proposed number must match what the server extracted. Ambiguous numbers need clarification.
2. The preparation tool resolves the action. For cancellation it matches the number and booking reference, or the doctor, date and time. When more than one booking fits, the assistant asks which visit the caller means.
3. The server generates the digit-by-digit question, synthesizes a private audio clip and measures its duration. The browser plays the clip. Its acknowledgement must match the current challenge and arrive after sufficient playback time.
4. A subsequent detected caller turn must contain an explicit affirmative in the final transcript. Interruptions and changed details invalidate the pending confirmation.
5. The mutation handler checks the confirmed action, canonical arguments and operation ID again. The caller receives a receipt only after the database operation succeeds. A cancellation in the same call requires a new read-back.

## Schedule and persistence

The clinic uses a writable SQLite database with foreign keys and WAL on local disk. Each operation uses its own connection. The clinic stores UTC starts and projects them to Indian clinic time. Slot generation is idempotent and extends over a rolling 14-day window.

| Relation | Responsibility |
| --- | --- |
| `doctors`, `slots` | Published roster and unique doctor/start pairs |
| `appointments` | Slot, patient name, phone digest, operation IDs, reference and cancellation time. A partial unique index allows a single active booking per slot. |
| `available_slots`, `public_bookings` | Public views of available and occupied slots |
| `schedule_events` | Trigger-generated sequence, event kind and slot ID committed with the change |

A snapshot from `GET /api/schedule` includes doctors, future availability, public appointments and a cursor. `GET /api/events` streams committed changes from that cursor. The dashboard refetches a consistent snapshot after a change or reset and retries after disconnection. `GET /api/availability` accepts doctor, specialty and date filters. The voice server calls the scheduling tools directly. Writes have no public REST route.

## Demo hosting boundary

Local development uses a single Uvicorn worker on loopback. A public host needs the same origin for its HTTPS frontend and signaling, a reverse proxy that streams SSE, persistent local storage, and a working TURN relay. Set the exact `VOICE_ORIGIN`, relay URLs and server-side shared secret. The server issues short-lived relay credentials. The demo admits up to two simultaneous calls with a five-minute connected-call budget. Reviewers can use their own keys locally. Reachability across external networks and provider billing limits must be checked for the particular hosted instance.

The spoken-number requirement permits a caller who knows a number to repeat it. Use fictional visits for recordings and public demonstrations. Private patient names live in SQLite, provider services receive call content, and the dashboard's public schedule contains doctor and slot details. A call panel clears its transcript and receipt when closed.
