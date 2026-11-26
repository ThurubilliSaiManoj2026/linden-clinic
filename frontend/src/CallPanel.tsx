import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { AudioLines, Check, Clock3, Mic, MicOff, Phone, PhoneOff, X } from 'lucide-react';
import { VoiceSession, type VoiceEvent, type CallPhase } from '../../backend/voice/web/session.js';
import { type Slot, isSlot, labelDay } from './schedule';
import { WaveMeter } from './Signal';

type Item =
  | { type: 'line'; speaker: string; text: string }
  | { type: 'receipt'; status: 'booked' | 'cancelled'; ref: string; slot: Slot };
type Phase = CallPhase | 'idle';
const clock = (ms: number) => {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  return [Math.floor(seconds / 60), seconds % 60].map((n) => String(n).padStart(2, '0')).join(':');
};
export function useClinicCall(onReceipt: () => void) {
  const [open, setOpen] = useState(false),
    [phase, setPhase] = useState<Phase>('idle'),
    [status, setStatus] = useState('');
  const [items, setItems] = useState<Item[]>([]),
    [partial, setPartial] = useState(''),
    [muted, setMuted] = useState(false);
  const [slot, setSlot] = useState<Slot | null>(null),
    [elapsed, setElapsed] = useState(0);
  const current = useRef<VoiceSession | null>(null),
    connectedAt = useRef<number | null>(null);
  const receipt = useRef(onReceipt);
  receipt.current = onReceipt;
  useEffect(
    () => () => {
      const s = current.current;
      current.current = null;
      s?.end('Call ended', false);
    },
    [],
  );
  useEffect(() => {
    if (phase !== 'connected') return;
    const timer = setInterval(() => {
      if (connectedAt.current !== null) setElapsed(performance.now() - connectedAt.current);
    }, 250);
    return () => clearInterval(timer);
  }, [phase]);
  function reset(target: Slot | null) {
    setItems([]);
    setPartial('');
    setMuted(false);
    setElapsed(0);
    connectedAt.current = null;
    setSlot(target);
  }
  function start(target: Slot | null = null) {
    if (current.current) return;
    reset(target);
    setOpen(true);
    const session = new VoiceSession((e: VoiceEvent) => {
      if (current.current !== session) return;
      if (e.type === 'state') {
        setPhase(e.phase);
        setStatus(e.text);
        if (e.phase === 'connected') {
          connectedAt.current = performance.now();
        }
        if (e.phase === 'ended') {
          if (connectedAt.current !== null) setElapsed(performance.now() - connectedAt.current);
          connectedAt.current = null;
          current.current = null;
          setPartial('');
        }
      } else if (e.type === 'partial') setPartial(e.text);
      else if (e.type === 'transcript' || e.type === 'notice') {
        if (e.type === 'transcript' && e.role === 'caller') setPartial('');
        const speaker = e.type === 'notice' ? 'Call' : e.role === 'caller' ? 'You' : 'Linden';
        setItems((rows) => [...rows, { type: 'line', speaker, text: e.text }]);
      } else if (e.type === 'receipt' && isSlot(e.slot)) {
        const item: Item = { type: 'receipt', status: e.status, ref: e.appointment_id, slot: e.slot };
        setItems((rows) => [...rows, item]);
        receipt.current();
      }
    });
    current.current = session;
    void session.start();
  }
  function close() {
    current.current?.end();
    setOpen(false);
    reset(null);
    setPhase('idle');
  }
  return {
    open,
    phase,
    status,
    items,
    partial,
    muted,
    slot,
    elapsed,
    analyser: current.current?.analysis ?? null,
    start,
    close,
    end: () => current.current?.end(),
    preview: (target: Slot) => {
      if (current.current) return;
      reset(target);
      setPhase('idle');
      setStatus('Ready to call');
      setOpen(true);
    },
    toggleMute: () => {
      if (current.current?.setMuted(!muted)) setMuted(!muted);
    },
  };
}
export function CallPanel({ call }: { call: ReturnType<typeof useClinicCall> }) {
  const dialog = useRef<HTMLDialogElement>(null),
    log = useRef<HTMLDivElement>(null),
    follow = useRef(true);
  const { open, phase, items, partial } = call;
  const active = ['connecting', 'permission', 'connected'].includes(phase);
  useLayoutEffect(() => {
    const node = dialog.current!;
    if (open && !node.open) {
      node.showModal();
      follow.current = true;
    }
    if (!open && node.open) node.close();
    if (open) document.body.classList.add('dialog-open');
    return () => document.body.classList.remove('dialog-open');
  }, [open]);
  useEffect(() => {
    if (log.current && follow.current) log.current.scrollTop = log.current.scrollHeight;
  }, [items, partial]);
  return (
    <dialog
      className="call-panel"
      ref={dialog}
      aria-labelledby="call-title"
      onCancel={(e) => {
        e.preventDefault();
        call.close();
      }}
    >
      <div className="call-head">
        <div className="flex items-center justify-between">
          <span className="call-tag">
            <AudioLines size={16} /> AI voice call
          </span>
          <button
            className="icon-button panel-close"
            onClick={call.close}
            aria-label={active ? 'End call and close' : 'Close call panel'}
          >
            <X size={19} />
          </button>
        </div>
        <h2 id="call-title">Appointment assistant</h2>
        <div className="call-state" role="status">
          <span className={'light ' + (phase === 'connected' ? 'on' : '')} />
          {phase === 'ended' ? 'Call ended' : call.status}
          {(phase === 'connected' || phase === 'ended') && (
            <span className="call-time">
              <Clock3 size={13} />
              {clock(call.elapsed)}
            </span>
          )}
        </div>
        <WaveMeter analyser={call.analyser} running={phase === 'connected'} />
      </div>
      <div className="transcript-title">
        <h3>Live transcript</h3>
        <Mic size={15} />
      </div>
      <div
        className="call-log"
        ref={log}
        role="log"
        aria-label="Call transcript"
        onScroll={(e) => {
          const n = e.currentTarget;
          follow.current = n.scrollHeight - n.scrollTop - n.clientHeight < 55;
        }}
      >
        {call.slot && (
          <div className="slot-hint">
            <strong>Your selected time</strong>
            <p>
              {call.slot.doctor_name} · {labelDay(call.slot.date, { day: 'numeric', month: 'short' })} ·{' '}
              {call.slot.time_slot} IST
            </p>
            {phase !== 'ended' && !items.some((item) => item.type === 'line' && item.speaker === 'You') && (
              <p>
                {phase === 'idle' ? 'Start the call, then say' : 'When the assistant greets you, say'}
                {' '}“I’d like to book {call.slot.doctor_name} on{' '}
                {labelDay(call.slot.date, { day: 'numeric', month: 'long' })} at {call.slot.time_slot}.”
              </p>
            )}
          </div>
        )}
        {!items.length && !call.slot && (
          <p className="transcript-empty">
            {phase === 'ended'
              ? 'No transcript for this call.'
              : phase === 'permission'
                ? 'Allow microphone access in your browser to join.'
                : 'Your conversation will appear here.'}
          </p>
        )}
        {items.map((item, i) =>
          item.type === 'receipt' ? (
            <div className="receipt" key={i}>
              <Check size={19} />
              <div>
                <strong>Appointment {item.status}</strong>
                <p>
                  {item.slot.doctor_name} ·{' '}
                  {labelDay(item.slot.date, { day: 'numeric', month: 'short' })} · {item.slot.time_slot}{' '}
                  IST
                </p>
                <small>Reference {item.ref}</small>
              </div>
            </div>
          ) : (
            <div className={'utterance ' + (item.speaker === 'You' ? 'caller' : '')} key={i}>
              <small>{item.speaker}</small>
              <p>{item.text}</p>
            </div>
          ),
        )}
        {partial && (
          <div className="utterance caller partial" aria-live="off">
            <small>You</small>
            <p>{partial}</p>
          </div>
        )}
        {phase === 'ended' && call.status !== 'Call ended' && (
          <p className="call-problem" role="alert">
            {call.status}
          </p>
        )}
      </div>
      <div className="call-actions">
        {active ? (
          <>
            <button
              className="button secondary"
              disabled={phase !== 'connected'}
              aria-pressed={call.muted}
              onClick={call.toggleMute}
            >
              {call.muted ? <MicOff size={16} /> : <Mic size={16} />} {call.muted ? 'Unmute' : 'Mute'}
            </button>
            <button className="button hangup" onClick={call.end}>
              <PhoneOff size={16} />
              End call
            </button>
          </>
        ) : (
          <>
            <button className="button secondary" onClick={call.close}>
              Close
            </button>
            <button className="button dark" onClick={() => call.start(call.slot)}>
              <Phone size={16} />
              {phase === 'ended' ? 'Call again' : 'Start call'}
            </button>
          </>
        )}
      </div>
    </dialog>
  );
}
