"""One Pipecat worker and one Gemini conversation per WebRTC call."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import (
    ErrorFrame,
    Frame,
    FunctionCallResultProperties,
    InterimTranscriptionFrame,
    LLMContextAssistantTurnFrame,
    LLMContextUserTurnFrame,
    TTSSpeakFrame,
    VADUserStartedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import (
    PipelineParams,
    PipelineWorker,
    ProcessorUnusablePolicy,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.elevenlabs.stt import CommitStrategy, ElevenLabsRealtimeSTTService
from pipecat.services.elevenlabs.tts import ElevenLabsTTSService
from pipecat.services.google.llm import GoogleLLMService
from pipecat.services.llm_service import FunctionCallParams
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.turns.user_start import VADUserTurnStartStrategy
from pipecat.turns.user_stop import SpeechTimeoutUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.utils.errors import ErrorCategory
from pipecat.workers.runner import WorkerRunner

from .config import STT_MODEL, TTS_MODEL, Config
from .turns import VoiceTurns


def tool_schemas(eligible: str | None) -> list[FunctionSchema]:
    text = {"type": "string"}
    filters = {k: text for k in ("doctor_name", "specialty", "date")}
    booking = {k: text for k in ("phone_number", "doctor_name", "date", "time_slot", "patient_name")}
    cancel = {
        "phone_number": text,
        "appointment_id_or_details": {
            "type": "object",
            "description": "Use reference alone, or any known doctor_name, date and time_slot. Empty if unknown.",
            "properties": {k: text for k in ("reference", "doctor_name", "date", "time_slot")},
        },
    }
    specs = [
        FunctionSchema(
            "check_doctor_availability",
            "Find future clinic slots. Omit unknown filters. Date may be today, tomorrow or ISO.",
            filters,
            [],
        ),
        FunctionSchema(
            "prepare_booking",
            "Start the server's spoken number confirmation after the caller selects a slot and gives their name and phone.",
            booking,
            list(booking),
        ),
        FunctionSchema(
            "prepare_cancellation",
            "Find the requested booking using the spoken phone and start its spoken number confirmation.",
            cancel,
            list(cancel),
        ),
    ]
    if eligible:
        args = booking if eligible == "book_appointment" else cancel
        specs.append(
            FunctionSchema(
                eligible, "Commit the confirmed action with the exact prepared details.", args, list(args)
            )
        )
    return specs


class Captions(FrameProcessor):
    def __init__(self, turns: VoiceTurns) -> None:
        super().__init__()
        self.turns = turns

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if direction == FrameDirection.DOWNSTREAM and isinstance(frame, InterimTranscriptionFrame):
            self.turns.emit({"type": "partial", "text": frame.text[:1000]})
        await self.push_frame(frame, direction)


class TurnBoundary(FrameProcessor):
    def __init__(self, turns: VoiceTurns, context: LLMContext) -> None:
        super().__init__()
        self.turns, self.context = turns, context

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if direction == FrameDirection.DOWNSTREAM:
            if isinstance(frame, VADUserStartedSpeakingFrame):
                self.turns.speech_started(frame.start_secs + max(0.0, time.time() - frame.timestamp))
                self.context.set_tools(tool_schemas(None))
            elif isinstance(frame, LLMContextUserTurnFrame) and not frame.speculation:
                self.turns.final_turn(frame.text)
                self.context.set_tools(tool_schemas(self.turns.eligible))
                self.turns.emit({"type": "transcript", "role": "caller", "text": frame.text})
        elif isinstance(frame, LLMContextAssistantTurnFrame) and frame.text:
            self.turns.emit({"type": "transcript", "role": "assistant", "text": frame.text})
        await self.push_frame(frame, direction)


@dataclass
class Services:
    stt: FrameProcessor
    llm: GoogleLLMService
    tts: FrameProcessor


def provider_services(config: Config, turns: VoiceTurns) -> Services:
    today = turns.schedule.today().isoformat()
    prompt = (
        f"You are a concise, warm receptionist at a fictional Indian outpatient clinic. Clinic date {today}, "
        "timezone Asia/Kolkata. Speak English. Handle scheduling only. Use the availability tool for every "
        "availability question. Offer at most three real options from its latest result. Ask one question at a time. "
        "For a booking collect doctor, selected slot, patient name and the phone number the caller says aloud. "
        "Use numeric phone digits, ISO calendar dates and 24-hour HH:MM in tools. For cancellation ask for the "
        "spoken number and reference or doctor, day and time if needed. Never infer identity from caller ID. "
        "Call prepare_booking or prepare_cancellation when the details are complete. The server speaks the "
        "number itself. Wait for the caller. When a commit tool becomes available, call it with the exact "
        "prepared arguments. A correction requires a new preparation. If the number is unclear ask for the full "
        "number again. Speak success only after a booked or cancelled tool receipt. State failures plainly. "
        "Keep references in the confirmation card; read one aloud on request."
    )
    return Services(
        ElevenLabsRealtimeSTTService(
            api_key=config.eleven,
            commit_strategy=CommitStrategy.MANUAL,
            settings=ElevenLabsRealtimeSTTService.Settings(model=STT_MODEL, language=Language.EN),
        ),
        GoogleLLMService(
            api_key=config.google,
            settings=GoogleLLMService.Settings(model=config.model, system_instruction=prompt),
        ),
        ElevenLabsTTSService(
            api_key=config.eleven,
            settings=ElevenLabsTTSService.Settings(model=TTS_MODEL, voice=config.voice, language=Language.EN),
        ),
    )


async def run_call(
    config: Config,
    peer: SmallWebRTCConnection,
    turns: VoiceTurns,
    services: Callable[[Config, VoiceTurns], Services] = provider_services,
) -> None:
    transport = SmallWebRTCTransport(peer, TransportParams(audio_in_enabled=True, audio_out_enabled=True))
    context = LLMContext(tools=tool_schemas(None))
    pair = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(
                sample_rate=16000, params=VADParams(start_secs=0.15, stop_secs=0.2)
            ),
            user_turn_strategies=UserTurnStrategies(
                start=[VADUserTurnStartStrategy()],
                stop=[SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=0.6)],
            ),
        ),
    )
    adapters = services(config, turns)

    async def dispatch(params: FunctionCallParams) -> None:
        result = await turns.invoke(params.function_name, dict(params.arguments))
        context.set_tools(tool_schemas(turns.eligible))
        await params.result_callback(
            result,
            properties=FunctionCallResultProperties(
                run_llm=result["status"] not in {"awaiting_spoken_confirmation", "turn_changed"}
            ),
        )

    for name in (
        "check_doctor_availability",
        "prepare_booking",
        "prepare_cancellation",
        "book_appointment",
        "cancel_appointment",
    ):
        adapters.llm.register_function(name, dispatch, timeout_secs=28)
    chain = Pipeline(
        [
            transport.input(),
            adapters.stt,
            Captions(turns),
            pair.user(),
            TurnBoundary(turns, context),
            adapters.llm,
            adapters.tts,
            transport.output(),
            pair.assistant(),
        ]
    )
    worker = PipelineWorker(
        chain,
        enable_rtvi=False,
        params=PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=24000),
        idle_timeout_secs=75,
        processor_unusable_policy=ProcessorUnusablePolicy.CANCEL,
    )

    @worker.event_handler("on_pipeline_started")
    async def ready(_: PipelineWorker, frame: Frame) -> None:
        turns.emit({"type": "ready"})
        await worker.queue_frame(
            TTSSpeakFrame(
                "Hello. I can check a doctor's availability, book a visit, or cancel an appointment. How can I help?"
            )
        )

    recoveries = 0
    service_names = {
        adapters.stt: "ElevenLabs transcription",
        adapters.llm: "Gemini",
        adapters.tts: "ElevenLabs speech",
    }

    @worker.event_handler("on_pipeline_error")
    async def pipeline_error(_: PipelineWorker, frame: ErrorFrame) -> None:
        nonlocal recoveries
        turns.discard()
        context.set_tools(tool_schemas(None))
        service = service_names.get(frame.processor, "Voice service")
        category = frame.category or ErrorCategory.UNKNOWN
        if (
            recoveries < 2
            and frame.processor
            and frame.processor.is_usable
            and category in {ErrorCategory.CONNECTIVITY, ErrorCategory.SERVER, ErrorCategory.CONTENT_FILTERED}
        ):
            recoveries += 1
            turns.emit(
                {
                    "type": "notice",
                    "text": f"{service} could not finish that turn. Please repeat your request.",
                }
            )
            return
        turns.emit(
            {
                "type": "error",
                "text": f"{service} reported {category.name.lower().replace('_', ' ')}. Check your connection or provider settings.",
            }
        )
        await worker.cancel(reason="Voice service error")

    @transport.event_handler("on_app_message")
    async def message(_: SmallWebRTCTransport, data: object, sender: str) -> None:
        if isinstance(data, dict) and isinstance(data.get("id"), str):
            if data.get("type") == "readback-ended":
                turns.playback_ended(data["id"])
            elif data.get("type") == "readback-failed" and turns.draft and turns.draft.token == data["id"]:
                turns.discard()
                await worker.queue_frame(
                    TTSSpeakFrame("I couldn't play the confirmation. Please ask me to try again.")
                )

    @transport.event_handler("on_client_disconnected")
    async def disconnected(_: SmallWebRTCTransport, client: SmallWebRTCConnection) -> None:
        turns.close()
        await worker.cancel(reason="Caller disconnected")

    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    running = asyncio.create_task(runner.run())
    try:
        await asyncio.shield(running)
    finally:
        turns.close()
        if not running.done():
            await runner.cancel(reason="Call ended")
            try:
                await asyncio.wait_for(running, timeout=8)
            except TimeoutError:
                running.cancel()
