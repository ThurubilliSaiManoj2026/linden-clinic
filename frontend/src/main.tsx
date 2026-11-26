import { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  AudioLines,
  CalendarCheck2,
  CalendarDays,
  CalendarRange,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock3,
  Globe2,
  Phone,
  SlidersHorizontal,
  Stethoscope,
} from 'lucide-react';
import {
  useSchedule,
  clinicDate,
  shiftDay,
  labelDay,
  type Schedule,
  type Doctor,
  type Slot,
} from './schedule';
import { CallPanel, useClinicCall } from './CallPanel';
import { SignalField } from './Signal';
import './style.css';

function Brand() {
  return (
    <span className="brand">
      <span className="brand-mark" aria-hidden="true">
        <i />
        <i />
        <i />
        <i />
      </span>
      Linden <span>Clinic</span>
    </span>
  );
}
function Avatar({ doctor, index }: { doctor: Doctor; index: number }) {
  const parts = doctor.name
    .replace(/^Dr\.?\s+/i, '')
    .trim()
    .split(/\s+/);
  return (
    <span aria-hidden="true" className={'avatar avatar-' + (index % 4)}>
      {parts[0][0]}
      {parts.length > 1 ? parts.at(-1)![0] : ''}
    </span>
  );
}
function Bookings({
  rows,
  changed,
  expanded,
  onExpand,
  loaded,
}: {
  rows: Slot[];
  changed: ReadonlySet<number>;
  expanded: boolean;
  onExpand: () => void;
  loaded: boolean;
}) {
  return (
    <section className={'surface bookings ' + (expanded ? 'wide' : '')} aria-labelledby="bookings-title">
      <div className="panel-heading">
        <span className="heading-icon">
          <CalendarCheck2 size={18} />
        </span>
        <h2 id="bookings-title">Upcoming appointments</h2>
        <span className="count" aria-label={rows.length + ' appointments'}>
          {loaded ? rows.length : '–'}
        </span>
      </div>
      {!loaded ? (
        <p className="panel-message">Waiting for the schedule…</p>
      ) : !rows.length ? (
        <div className="empty-bookings">
          <div className="calendar-art" aria-hidden="true">
            <CalendarRange size={31} strokeWidth={1.3} />
          </div>
          <strong>No upcoming appointments</strong>
          <p>Confirmed visits will appear here.</p>
        </div>
      ) : (
        <ul className="booking-list">
          {(expanded ? rows : rows.slice(0, 4)).map((s) => (
            <li key={s.slot_id} className={changed.has(s.slot_id) ? 'changed' : ''}>
              <span className="date-tile">
                <small>{labelDay(s.date, { month: 'short' })}</small>
                <b>{Number(s.date.slice(-2))}</b>
              </span>
              <span>
                <strong>{s.doctor_name}</strong>
                <small>{s.specialty}</small>
              </span>
              <time>
                {s.time_slot} <small>IST</small>
              </time>
            </li>
          ))}
        </ul>
      )}
      {!expanded && rows.length > 4 && (
        <button className="text-action" onClick={onExpand}>
          View all {rows.length} appointments <ArrowRight size={15} />
        </button>
      )}
    </section>
  );
}
function SchedulePanel({
  data,
  date,
  first,
  choose,
  selectedSpecialty,
  filter,
  changed,
  onSlot,
}: {
  data: Schedule | null;
  date: string;
  first: string;
  choose: (v: string) => void;
  selectedSpecialty: string;
  filter: (v: string) => void;
  changed: ReadonlySet<number>;
  onSlot: (slot: Slot) => void;
}) {
  const [week, setWeek] = useState(0);
  const second = shiftDay(first, 7);
  const previousFirst = useRef(first);
  useEffect(() => {
    if (previousFirst.current !== first) {
      previousFirst.current = first;
      setWeek(date >= second ? 1 : 0);
    }
  }, [first, date, second]);
  const start = week === 0 ? first : second,
    days = Array.from({ length: 7 }, (_, i) => shiftDay(start, i));
  const specialties = Array.from(new Set(data?.doctors.map((d) => d.specialty) ?? [])).sort();
  const doctors =
    data?.doctors.filter((d) => !selectedSpecialty || d.specialty === selectedSpecialty) ?? [];
  function changeWeek(next: number) {
    setWeek(next);
    choose(shiftDay(date, 7 * (next - week)));
  }
  return (
    <section className="surface schedule" aria-labelledby="schedule-title">
      <div className="schedule-head">
        <div className="panel-heading">
          <span className="heading-icon">
            <Stethoscope size={19} />
          </span>
          <h2 id="schedule-title">Doctor availability</h2>
        </div>
        <label className="select-wrap">
          <SlidersHorizontal size={14} />
          <select
            aria-label="Filter by specialty"
            value={selectedSpecialty}
            onChange={(e) => filter(e.target.value)}
          >
            <option value="">All specialties</option>
            {specialties.map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
          <ChevronDown size={13} />
        </label>
      </div>
      <div className="week-heading">
        <span>
          <CalendarDays size={15} />
          {labelDay(date, { month: 'long', year: 'numeric' })}
        </span>
        <div className="week-buttons">
          <button
            className="icon-button"
            disabled={!week}
            onClick={() => changeWeek(0)}
            aria-label="Previous week"
          >
            <ChevronLeft size={16} />
          </button>
          <button
            className="icon-button"
            disabled={!!week}
            onClick={() => changeWeek(1)}
            aria-label="Next week"
          >
            <ChevronRight size={16} />
          </button>
        </div>
      </div>
      <div className="days" role="group" aria-label="Choose clinic date">
        {days.map((day) => (
          <button
            key={day}
            aria-pressed={date === day}
            aria-label={labelDay(day, {
              weekday: 'long',
              month: 'long',
              day: 'numeric',
              year: 'numeric',
            })}
            onClick={() => choose(day)}
          >
            <span>{labelDay(day, { weekday: 'short' })}</span>
            <strong>{Number(day.slice(-2))}</strong>
          </button>
        ))}
      </div>
      <div className="roster-captions">
        <span>Doctor</span>
        <span>Available times · IST</span>
      </div>
      {!data && <p className="panel-message">Waiting for the roster…</p>}
      <ul className="doctors">
        {doctors.map((d) => {
          const slots = data!.available_slots.filter((s) => s.doctor_id === d.id && s.date === date);
          const updated = [
            ...slots,
            ...data!.appointments.filter((s) => s.date === date && s.doctor_id === d.id),
          ].some((s) => changed.has(s.slot_id));
          return (
            <li className={updated ? 'changed' : ''} key={d.id}>
              <div className="person">
                <Avatar doctor={d} index={data!.doctors.indexOf(d)} />
                <div>
                  <strong>{d.name}</strong>
                  <small>{d.specialty}</small>
                </div>
              </div>
              <div className="slots">
                {slots.length ? (
                  slots.map((s) => (
                    <button
                      key={s.slot_id}
                      onClick={() => onSlot(s)}
                      aria-label={'Call about ' + d.name + ' at ' + s.time_slot + ' IST on ' + date}
                    >
                      {s.time_slot}
                    </button>
                  ))
                ) : (
                  <span className="no-slots">No open slots</span>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
function App() {
  const { data, sync, changed, refresh } = useSchedule();
  const call = useClinicCall(refresh);
  const first = clinicDate(data?.as_of_utc ?? Date.now() / 1000, 'Asia/Kolkata'),
    last = shiftDay(first, 13);
  const [selected, pick] = useState<string | null>(null),
    [specialty, filter] = useState('');
  const [view, setView] = useState<'overview' | 'appointments'>(() =>
    location.hash === '#appointments' ? 'appointments' : 'overview',
  );
  useEffect(() => {
    const change = () => setView(location.hash === '#appointments' ? 'appointments' : 'overview');
    window.addEventListener('hashchange', change);
    return () => window.removeEventListener('hashchange', change);
  }, []);
  const days = data ? [...data.available_slots, ...data.appointments].map((s) => s.date).sort() : [];
  const date = selected && selected >= first && selected <= last ? selected : (days[0] ?? first);
  const openSlots = data?.available_slots.filter((s) => s.date === date).length ?? 0;
  const bookedSlots = data?.appointments.filter((s) => s.date === date).length ?? 0;
  const showBookings = () => {
    location.hash = 'appointments';
  };
  const goOverview = () => {
    location.hash = 'overview';
  };
  return (
    <>
      <a className="skip" href="#content">
        Skip to content
      </a>
      <header className="masthead">
        <div className="mast-inner">
          <a className="logo-link" href="#overview" aria-label="Linden Clinic overview">
            <Brand />
          </a>
          <nav aria-label="Main navigation">
            <a href="#overview" aria-current={view === 'overview' ? 'page' : undefined}>
              Overview
            </a>
            <a href="#appointments" aria-current={view === 'appointments' ? 'page' : undefined}>
              Appointments
            </a>
          </nav>
          <span className="local-zone">
            <Globe2 size={15} /> Kolkata <i /> IST
          </span>
        </div>
      </header>
      <main id="content" className="main-wrap">
        <div className="page-title">
          <div>
            <p className="today">
              {labelDay(first, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}
            </p>
            <h1>{view === 'overview' ? 'Reception desk' : 'Appointments'}</h1>
          </div>
          <span className={'sync ' + (sync === 'Live' ? 'live' : '')} role="status">
            <i />
            {sync === 'Live' ? 'Live schedule' : sync}
          </span>
        </div>
        {sync === 'Reconnecting' && (
          <div role="status" className="connection-note">
            <span>{data ? 'Showing the last available schedule.' : 'Reconnecting to the clinic.'}</span>
            <button onClick={refresh}>Retry</button>
          </div>
        )}
        {view === 'overview' ? (
          <>
            <section className="voice-banner" aria-labelledby="voice-banner-title">
              <div className="banner-grain" />
              <SignalField />
              <div className="hero-copy">
                <span className="voice-label">
                  <AudioLines size={16} /> AI voice assistant
                </span>
                <h2 id="voice-banner-title">
                  Book by <em>voice.</em>
                </h2>
                <p>Find a doctor, book a visit, or cancel by voice.</p>
                <button className="button hero-button" onClick={() => call.start()}>
                  <Phone size={16} /> Try call <ArrowUpRight size={16} />
                </button>
              </div>
            </section>
            <div className="dashboard-grid">
              <SchedulePanel
                {...{ data, date, first, changed }}
                choose={pick}
                selectedSpecialty={specialty}
                filter={filter}
                onSlot={call.preview}
              />
              <aside>
                <Bookings
                  rows={data?.appointments ?? []}
                  changed={changed}
                  expanded={false}
                  onExpand={showBookings}
                  loaded={!!data}
                />
                <section className="day-summary" aria-label="Selected day summary">
                  <div>
                    <Activity size={16} />
                    <h2>Day at a glance</h2>
                    <small>{labelDay(date, { month: 'short', day: 'numeric' })}</small>
                  </div>
                  <dl>
                    <div>
                      <dt>Open slots</dt>
                      <dd>{data ? openSlots : '–'}</dd>
                    </div>
                    <div>
                      <dt>Booked visits</dt>
                      <dd>{data ? bookedSlots : '–'}</dd>
                    </div>
                  </dl>
                </section>
              </aside>
            </div>
          </>
        ) : (
          <>
            <div className="appointment-toolbar">
              <button className="text-action" onClick={goOverview}>
                <ChevronLeft size={15} />
                Back to overview
              </button>
              <button className="button dark" onClick={() => call.start()}>
                <Phone size={16} />
                Try call
              </button>
            </div>
            <Bookings
              rows={data?.appointments ?? []}
              changed={changed}
              expanded
              onExpand={showBookings}
              loaded={!!data}
            />
          </>
        )}
        <footer>
          <span>
            <span className="footer-mark">✳</span> Linden Clinic
          </span>
          <span>
            <Clock3 size={13} /> All times in India Standard Time
          </span>
        </footer>
      </main>
      <CallPanel call={call} />
    </>
  );
}
const root = document.getElementById('root');
if (root) createRoot(root).render(<App />);
