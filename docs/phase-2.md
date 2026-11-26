# Phase 2 · Run the appointment backend on Windows

Use the `voice-clinic` directory where the Phase 1 tests passed. The update adds the shared scheduling service, three call tools, FastAPI routes, dependency lock and tests. It uses schema version 1 and the existing `var/clinic.sqlite3`. The tests create their own temporary databases.

## 1. Apply the update

Save `voice-clinic-phase-2-update.zip` in your Windows Downloads folder. In your existing Git Bash project terminal, run the extraction once.

```bash
./.venv/Scripts/python.exe -m zipfile -e "$HOME/Downloads/voice-clinic-phase-2-update.zip" .
ls backend/clinic/api.py backend/clinic/tools.py backend/requirements.txt
```

The three paths should be listed. The archive contains only new Phase 2 files. Keep your existing database, virtual environment and Phase 1 source in the project folder.

## 2. Install the backend packages

```bash
./.venv/Scripts/python.exe -m pip install --require-hashes --only-binary=:all: -r backend/requirements.txt
./.venv/Scripts/python.exe -m pip check
```

Wait for the first command to finish. The second should print `No broken requirements found.` The lock pins all runtime dependencies, including FastAPI, Uvicorn and the phone-number parser. These commands need a connection to the Python package index. Provider keys are needed when connecting the live voice services in Phase 3.

## 3. Verify the Windows checkout

```bash
./.venv/Scripts/python.exe -W error -m unittest discover -s backend/tests -v
```

Expected result is 29 passing tests. The suite includes three real HTTP tests that start Uvicorn on temporary loopback ports, subscribe to SSE, exercise a confirmed booking and cancellation, and verify the dashboard's public projection. Other tests cover simultaneous bookings, correction and interruption, phone-scoped cancellation, request retries, storage rollback, and all original schema tests.

## 4. Start the local server

```bash
./.venv/Scripts/python.exe -m uvicorn backend.clinic.api:create_app --factory --host 127.0.0.1 --port 8000
```

Keep that terminal open. Open [readiness](http://127.0.0.1:8000/api/health) in your browser. You should see `{"status":"ready"}`. Then try [tomorrow's cardiology availability](http://127.0.0.1:8000/api/availability?specialty=Cardiology&date=tomorrow) and the [live schedule snapshot](http://127.0.0.1:8000/api/schedule). If tomorrow is a Sunday, the availability list for that day is empty. Ctrl+C stops the server.

PowerShell users can run the install, test and server commands with `.\.venv\Scripts\python.exe`. For the extraction step use `"$HOME\Downloads\voice-clinic-phase-2-update.zip"` in PowerShell or `"%USERPROFILE%\Downloads\voice-clinic-phase-2-update.zip"` in CMD.

## HTTP contract

| Request | Result |
| --- | --- |
| `GET /api/health` | Database readiness. A storage fault returns HTTP 503. |
| `GET /api/availability` | Optional `doctor_name`, `specialty` and `date` filters. The result contains up to six ordered future options and a `has_more` flag. Dates accept YYYY-MM-DD, today or tomorrow in clinic time. Narrow by doctor and day for a shorter list. |
| `GET /api/schedule` | Doctors, all future available slots and active booked slots within the 14-day window, plus a cursor read in the same transaction. The upper date boundary is exclusive. |
| `GET /api/events` | Pass the snapshot's opaque cursor as the `cursor` query parameter. EventSource sends `Last-Event-ID` on reconnect, which takes precedence. The stream emits committed `schedule` events with sequence, kind and slot ID. |

The initial Phase 1 seed counts every scheduled start in its fixed window. Today's dashboard omits slots that have already started. Startup and the clinic-midnight refresh extend the rolling schedule. `CLINIC_DB_PATH` overrides the default local database location. Start with a single worker so the stream generation and later voice sessions share one process.

Take the initial snapshot, subscribe with its cursor, then refresh on each schedule event. A `reset` event means the server generation changed or the cursor is invalid for the event history. Close that subscription and start again with a new snapshot. The browser can coalesce consecutive invalidations into one refresh. Public rows include doctor, slot and clinic time. The private booking reference, patient name and phone digest are omitted.

## Voice integration contract for Phase 3

Construct one `CallTools` object per call with the shared `Schedule` and the same stable 32-byte secret held by the server. Persist that secret across restarts when retaining appointments. The database stores an HMAC of the canonical E.164 phone number. The default region for national numbers is India. The demo uses synthetic patient information.

1. Register `check_doctor_availability(doctor_name, specialty, date)` for availability. Supply the caller's finalized phone digits and chosen details to the private preparation step once collected. The tool boundary accepts normalized numeric input; interpreting spoken digit words belongs in the voice adapter.
2. Use `prepare_booking` or `prepare_cancellation` in trusted call code. Speak its `readback` text and retain its challenge ID on the server. Cancellation accepts a ten-character reference or a mapping with any of `doctor_name`, `date` and `time_slot`. Empty details are valid only when the confirmed number has one matching upcoming appointment. Ambiguous matches request clarification. Booking dates and structured cancellation dates are ISO calendar dates and times use HH:MM in clinic time.
3. Pass the same challenge ID to `readback_played` once that audio finishes playing. Feed the immediately following final caller response to `verbal_response`. On an interrupted read-back or changed details, call `invalidate` and prepare a fresh challenge. Interim text cannot authorize a mutation. The media adapter owns turn attribution and the ordering of playback, interruption and transcription events.
4. Expose the mutation named by `eligible_mutation` to the model. The server checks the arguments against the confirmed action again inside `book_appointment` or `cancel_appointment`. Run synchronous database/tool work off the voice event loop. End the session with `close`.
5. Use the private committed receipt for the in-call card. A duplicate delivery of the same confirmed tool request reuses its request ID. A different caller claiming the last slot receives `slot_unavailable`. A retryable storage failure preserves the same request. A cancellation targets the original reference, even when another caller subsequently rebooks that slot.

The HTTP service exposes reads only. Playback and affirmative responses in the automated tests are simulated control events. Real microphone input, provider audio, interruption timing and public WebRTC connectivity are verified in the later voice and integration phases.
