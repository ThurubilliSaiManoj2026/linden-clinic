import { useCallback, useEffect, useRef, useState } from 'react';

export type Doctor = { id: string; name: string; specialty: string };
export type Slot = {
  slot_id: number;
  doctor_id: string;
  doctor_name: string;
  specialty: string;
  date: string;
  time_slot: string;
  starts_at_utc: number;
};
export type Schedule = {
  cursor: string;
  revision: number;
  as_of_utc: number;
  timezone: string;
  doctors: Doctor[];
  available_slots: Slot[];
  appointments: Slot[];
};
type Sync = 'Loading' | 'Live' | 'Connecting' | 'Reconnecting';

function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}
function isDoctor(value: unknown): value is Doctor {
  return (
    object(value) &&
    typeof value.id === 'string' &&
    typeof value.name === 'string' &&
    typeof value.specialty === 'string'
  );
}
export function isSlot(value: unknown): value is Slot {
  return (
    object(value) &&
    Number.isSafeInteger(value.slot_id) &&
    Number.isSafeInteger(value.starts_at_utc) &&
    typeof value.doctor_id === 'string' &&
    typeof value.doctor_name === 'string' &&
    typeof value.specialty === 'string' &&
    typeof value.date === 'string' &&
    /^\d{4}-\d{2}-\d{2}$/.test(value.date) &&
    typeof value.time_slot === 'string' &&
    /^\d{2}:\d{2}$/.test(value.time_slot)
  );
}
function isSchedule(v: unknown): v is Schedule {
  return (
    object(v) &&
    typeof v.cursor === 'string' &&
    /^[a-f0-9]{24}:\d+$/.test(v.cursor) &&
    Number.isSafeInteger(v.as_of_utc) &&
    Number.isSafeInteger(v.revision) &&
    v.timezone === 'Asia/Kolkata' &&
    Array.isArray(v.doctors) &&
    v.doctors.every(isDoctor) &&
    Array.isArray(v.available_slots) &&
    v.available_slots.every(isSlot) &&
    Array.isArray(v.appointments) &&
    v.appointments.every(isSlot)
  );
}
export function useSchedule() {
  const [data, setData] = useState<Schedule | null>(null);
  const [sync, setSync] = useState<Sync>('Loading');
  const [changed, setChanged] = useState<ReadonlySet<number>>(new Set());
  const requestRefresh = useRef<() => void>(() => {});
  const refresh = useCallback(() => requestRefresh.current(), []);
  useEffect(() => {
    let alive = true,
      fetching = false,
      again = false,
      previous: Schedule | null = null;
    let stream: EventSource | null = null,
      request: AbortController | null = null;
    let retry = 0,
      highlight = 0,
      retryMs = 800;
    const closeStream = () => {
      stream?.close();
      stream = null;
    };
    function queue(ms: number) {
      window.clearTimeout(retry);
      retry = window.setTimeout(load, ms);
    }
    async function load() {
      if (!alive) return;
      if (fetching) {
        again = true;
        return;
      }
      fetching = true;
      closeStream();
      request = new AbortController();
      const timeout = window.setTimeout(() => request?.abort(), 10000);
      try {
        const response = await fetch('/api/schedule', { cache: 'no-store', signal: request.signal });
        if (!response.ok) throw new Error('Schedule unavailable');
        const snapshot: unknown = await response.json();
        if (!isSchedule(snapshot)) throw new Error('Unexpected schedule');
        if (!alive) return;
        if (previous) {
          const old = new Set(previous.appointments.map((s) => s.slot_id));
          const now = new Set(snapshot.appointments.map((s) => s.slot_id));
          const diff = new Set([...old, ...now].filter((id) => old.has(id) !== now.has(id)));
          if (diff.size) {
            setChanged(diff);
            window.clearTimeout(highlight);
            highlight = window.setTimeout(() => setChanged(new Set()), 2400);
          }
        }
        previous = snapshot;
        setData(snapshot);
        const source = new EventSource('/api/events?cursor=' + encodeURIComponent(snapshot.cursor));
        stream = source;
        source.onopen = () => {
          if (stream === source) {
            retryMs = 800;
            setSync('Live');
          }
        };
        // Resubscribe at the new snapshot cursor, including after server generation changes.
        const invalidate = () => {
          if (stream === source) {
            closeStream();
            queue(50);
          }
        };
        source.addEventListener('schedule', invalidate);
        source.addEventListener('reset', invalidate);
        source.onerror = () => {
          if (stream !== source) return;
          closeStream();
          setSync('Reconnecting');
          queue(retryMs);
          retryMs = Math.min(12000, retryMs * 2);
        };
        setSync((s) => (s === 'Live' ? s : 'Connecting'));
      } catch {
        if (alive) {
          setSync('Reconnecting');
          queue(retryMs);
          retryMs = Math.min(12000, retryMs * 2);
        }
      } finally {
        clearTimeout(timeout);
        fetching = false;
        if (alive && again) {
          again = false;
          queue(0);
        }
      }
    }
    const wake = () => {
      if (!document.hidden) queue(0);
    };
    requestRefresh.current = () => queue(0);
    void load();
    // Refresh the clock boundary even when nobody books or cancels a slot.
    const timer = setInterval(wake, 45000);
    document.addEventListener('visibilitychange', wake);
    window.addEventListener('online', wake);
    return () => {
      alive = false;
      requestRefresh.current = () => {};
      closeStream();
      request?.abort();
      clearInterval(timer);
      clearTimeout(retry);
      clearTimeout(highlight);
      document.removeEventListener('visibilitychange', wake);
      window.removeEventListener('online', wake);
    };
  }, []);
  return { data, sync, changed, refresh };
}

export function clinicDate(seconds: number, zone: string): string {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: zone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(seconds * 1000);
  const part = (key: string) => parts.find((p) => p.type === key)!.value;
  return [part('year'), part('month'), part('day')].join('-');
}
export function shiftDay(day: string, count: number): string {
  const d = new Date(day + 'T12:00:00Z');
  d.setUTCDate(d.getUTCDate() + count);
  return d.toISOString().slice(0, 10);
}
export function labelDay(day: string, format: Intl.DateTimeFormatOptions): string {
  return new Intl.DateTimeFormat('en-GB', { ...format, timeZone: 'UTC' }).format(
    new Date(day + 'T12:00:00Z'),
  );
}
