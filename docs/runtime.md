# Runtime verification · 25 November 2026

| Component | Selection | Verification |
| --- | --- | --- |
| Python | CPython 3.14.10, standard x64 build | Windows x86-64 and Linux x86-64 dependency resolution succeeded for the selected Pipecat extras. On Linux, all five integration classes imported and their constructor signatures were inspected. |
| Latest stable Python checked | CPython 3.15.2 | The Phase 1 suite also passes here. The Windows voice dependency resolver fails because ONNX Runtime lacks a compatible CPython 3.15 wheel. Installing the compatible runtime from the start keeps one environment for the project. |
| Node.js | 26.13.1 LTS | The official release lists Windows x64 and ARM64 installers. The Linux x64 distribution checksum was validated against the official release list and the executable reported v26.13.1. |
| Pipecat | pipecat-ai 1.17.0 | Checked the published wheel, its dependency metadata and the installed package. The requested extras are elevenlabs, google, silero and webrtc. |
| ElevenLabs | Pipecat streaming STT and TTS adapters | Checked the standalone elevenlabs 2.80.0 release wheel. Pipecat 1.17.0's two selected adapters use the provider protocol directly. The standalone SDK is unnecessary for these paths. |
| Native voice dependencies | ONNX Runtime 1.32.0, aiortc 1.16.0 | Both resolved on Windows x86-64 and imported as dependencies of the selected integrations on Linux. |

The Linux check installed the resolved voice dependency set into an isolated environment. The dependency checker passed. A platform-independent wheel was built from the docopt 0.6.2 source release for the binary-only resolution check. Normal Windows dependency resolution for 3.14.10 also succeeded. Native Windows execution, live provider calls and public network tests are later integration checks.

The Linux Phase 1 suite ran on both interpreters with SQLite 3.53.1 and warnings treated as errors. For setup on Windows, use the launcher's exact minor version selector in the README, then use the project virtual environment's interpreter.

For final installation and voice test results, see [release verification](verification.md).

## Provider interfaces checked

| Integration | Class inspected in the installed Pipecat wheel |
| --- | --- |
| Inbound audio activity | `pipecat.audio.vad.silero.SileroVADAnalyzer` |
| Streaming speech recognition | `pipecat.services.elevenlabs.stt.ElevenLabsRealtimeSTTService` |
| Tool-calling language model | `pipecat.services.google.llm.GoogleLLMService` |
| Streaming speech synthesis | `pipecat.services.elevenlabs.tts.ElevenLabsTTSService` |
| Public browser media | `pipecat.transports.smallwebrtc.transport.SmallWebRTCTransport` |

The Phase 3 build will verify handler registration, client events, STT finalization, TTS playback and interruption behavior against its locked dependencies. Select and record a Gemini model available to the configured account after a live tool-call check.

## Release references

- [Python release listing](https://www.python.org/downloads/) · [Python 3.14.10](https://www.python.org/downloads/release/python-31410/)
- [Node.js release](https://nodejs.org/en/blog/release/v26.13.1) · [Node.js release index](https://nodejs.org/dist/index.json)
- [Pipecat 1.17.0 release](https://pypi.org/project/pipecat-ai/1.17.0/) · [ElevenLabs 2.80.0 release](https://pypi.org/project/elevenlabs/2.80.0/) · [ONNX Runtime 1.32.0 release files](https://pypi.org/project/onnxruntime/1.32.0/#files)
