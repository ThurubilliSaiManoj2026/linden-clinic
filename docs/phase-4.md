# Phase 4 · Linden Clinic reception dashboard

Use the existing Windows checkout where the voice call succeeded. The update contains the React source, dependency lock, compiled frontend, dashboard entry point, shared call transport, and tests. It updates the Phase 3 diagnostic client and its route registration. If you have custom edits to those two files, save them before applying the update.

## First Windows checkpoint

Save `voice-clinic-phase-4-update.zip` in Downloads. In the terminal running Uvicorn, press Ctrl+C once. From the existing `voice-clinic` root in Git Bash, run:

```bash
./.venv/Scripts/python.exe -m zipfile -e "$HOME/Downloads/voice-clinic-phase-4-update.zip" .
./.venv/Scripts/python.exe -m uvicorn backend.dashboard:create_app --factory --host 127.0.0.1 --port 8000
```

Open [the reception dashboard](http://127.0.0.1:8000/). The compiled page runs without installing Node on the reviewer’s laptop. The voice settings, database and environment from Phase 3 are used by the new server. Leave that terminal open. Select the date of the restored slot and check Dr Asha Rao’s times. Dates follow the rolling two-week clinic schedule in Asia/Kolkata. The initial selection is the first date with a scheduled visit or an available slot.

## Try the dashboard in two tabs

1. Open the dashboard twice. Pick the same date in both tabs. Calls can start from **Try call** or from the time shown for a doctor. Selecting a time opens a call panel with that slot for reference.
2. Use a fictional name and phone number. Ask for an available visit and wait for the assistant to read the number back. Interrupt the first read-back and verify that the other tab still offers the slot. Ask to continue and confirm after the entire fresh read-back.
3. A receipt containing the reference should appear inside the call panel. The other tab should remove that slot and display the public booking with its doctor, date and time. Click **Mute** and **Unmute** and check that audio capture follows the control.
4. Cancel in the same call. Give a fresh confirmation and check that the second tab restores the slot without refreshing. End the call. The timer stops and the microphone track is released. Closing the panel clears its transcript and private receipt from the React state.

## Build from source

Use the version in `frontend/.node-version` (Node 26.13.1). From the repo root in Git Bash:

```bash
cd frontend
npm ci
npm test
npm run build
cd ..
./.venv/Scripts/python.exe -W error -m unittest discover -s backend/tests -v
```

The build type-checks TypeScript and creates `frontend/dist`. Vite may print a client-directive warning from the icon package. This dashboard runs entirely in the browser. Source changes require rebuilding. The ZIP includes the compiled files for the Windows checkpoint. The Git repository uses the lockfile to reproduce them.

## Runtime details

The dashboard, audio signaling, and API share one origin and one Uvicorn process. A snapshot from `/api/schedule` supplies a cursor for `/api/events`. A committed schedule event or a stream reset triggers a fresh snapshot. A disconnected client shows its last schedule while it retries. The public roster uses the same read model as the availability API. A periodic refresh removes elapsed slots when no mutation occurs.

The dashboard and `/voice-check` share the WebRTC and read-back player. The voice drawer uses the real peer connection for call state, playback acknowledgement for spoken confirmation, microphone-track enablement for mute, and an audio analyser for the waveform. Fonts, icons, scripts and styles are served locally. The ZIP includes notices for bundled third-party assets.
