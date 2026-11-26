# Pipeline description

I built Linden Clinic so a caller can book or cancel a visit from the browser. Pipecat carries the call over WebRTC. Silero detects speech, ElevenLabs transcribes it, and Gemini checks doctor availability through Python tools. Before a booking or cancellation, the assistant reads the spoken phone number back and waits for a clear yes. SQLite records the change, and the dashboard updates the other open tabs through server-sent events. ElevenLabs also voices the replies.
