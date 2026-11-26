# Release verification · 26 November 2026

| Check | Evidence |
| --- | --- |
| Fresh source setup | Cloned the source into a new directory on Linux x86-64, created a standard CPython 3.14.10 virtual environment, installed the hash-locked binary packages with pip and ran `pip check`. All 84 Linux pins passed preflight, including a Silero inference. |
| Windows dependency set | Verified wheel hashes for all 86 entries of the Windows CPython 3.14 x64 lock. The developer’s Windows installation previously passed the voice preflight and live call checks. |
| Backend | 40 tests passed with warnings treated as errors. They cover schema initialization, concurrent slot claims, retry behavior, phone-scoped cancellation, public API/SSE, voice tool registration, playback timing and call admission. |
| Frontend | A fresh npm install from the lockfile, TypeScript check and Vite production build succeeded. Two playback tests passed, including cancellation of a pending acknowledgement after an interruption. |
| Browser integration | Chromium spoke through a generated microphone track into real WebRTC and Silero. Scripted provider responses drove the Google adapter and the real appointment tools. The test observed the full read-back acknowledgement before sending each affirmative, verified a matching private booking/cancellation reference, and watched the second tab remove and reopen the slot without reloading. It also verified mute and microphone release. |
| Interruption | A separate local WebRTC run interrupted the confirmation. The caller received no success receipt and the second tab kept the slot available. |
| Live providers | On Windows, a real browser call booked a demo visit with Dr Dev Shah for November 27 at 10:30 IST. A later call read back the number again, accepted a spoken confirmation, cancelled the visit and restored that time to availability. |

## Reproduce

Use the [README setup and verification commands](../README.md#verify-the-release). The Python tests use temporary databases. The browser test binds its own server to port 18641 on loopback. It creates a temporary SQLite store and uses generated test credentials. The microphone signal comes from the bundled spoken fixture, and its transcribed text and cloud responses are scripted. The fixture says “I would like an appointment” and was generated with Flite. The browser test can also use a locally installed Chromium executable via the optional `CLINIC_TEST_CHROMIUM` process variable.

Run the [recording checklist](demo.md) with a physical microphone to evaluate the live provider experience. The reported clean install ran on Linux. The live evidence came from the existing Windows installation. Public deployment, TURN across external networks and a load or latency benchmark are outside these results.
