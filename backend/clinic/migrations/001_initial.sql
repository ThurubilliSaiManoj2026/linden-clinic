-- Version 1. The initializer applies this migration and its version in one transaction.
CREATE TABLE doctors (
    id TEXT PRIMARY KEY CHECK (length(id) BETWEEN 1 AND 64),
    name TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK (length(trim(name)) BETWEEN 1 AND 100),
    specialty TEXT NOT NULL COLLATE NOCASE CHECK (length(trim(specialty)) BETWEEN 1 AND 80)
) STRICT;

-- All appointments last 30 minutes. Aligned starts rule out overlapping slots per doctor.
CREATE TABLE slots (
    id INTEGER PRIMARY KEY,
    doctor_id TEXT NOT NULL REFERENCES doctors(id) ON DELETE RESTRICT,
    starts_at_utc INTEGER NOT NULL CHECK (
        starts_at_utc BETWEEN 0 AND 253402298999 AND starts_at_utc % 1800 = 0
    ),
    UNIQUE (doctor_id, starts_at_utc)
) STRICT;

CREATE INDEX slots_by_start ON slots(starts_at_utc, doctor_id);

-- The phone lookup value is a keyed SHA-256 digest of the normalized spoken number.
CREATE TABLE appointments (
    id TEXT PRIMARY KEY CHECK (length(id) = 10 AND id NOT GLOB '*[^A-Z0-9]*'),
    slot_id INTEGER NOT NULL REFERENCES slots(id) ON DELETE RESTRICT,
    phone_digest BLOB NOT NULL CHECK (length(phone_digest) = 32),
    patient_name TEXT NOT NULL CHECK (
        length(trim(patient_name)) BETWEEN 1 AND 80 AND patient_name = trim(patient_name)
    ),
    booking_request_id TEXT NOT NULL UNIQUE CHECK (length(booking_request_id) BETWEEN 1 AND 128),
    booked_at_utc INTEGER NOT NULL CHECK (booked_at_utc >= 0),
    cancelled_at_utc INTEGER CHECK (cancelled_at_utc >= booked_at_utc),
    cancellation_request_id TEXT UNIQUE CHECK (length(cancellation_request_id) BETWEEN 1 AND 128),
    CHECK ((cancelled_at_utc IS NULL) = (cancellation_request_id IS NULL))
) STRICT;

CREATE UNIQUE INDEX one_active_booking_per_slot
    ON appointments(slot_id) WHERE cancelled_at_utc IS NULL;
CREATE INDEX active_appointments_by_phone
    ON appointments(phone_digest, slot_id) WHERE cancelled_at_utc IS NULL;

CREATE VIEW available_slots AS
    SELECT s.id, s.doctor_id, s.starts_at_utc
    FROM slots AS s
    WHERE NOT EXISTS (
        SELECT 1 FROM appointments AS a
        WHERE a.slot_id = s.id AND a.cancelled_at_utc IS NULL
    );

-- Public rows omit both caller data and the private confirmation reference.
CREATE VIEW public_bookings AS
    SELECT s.id AS slot_id, s.doctor_id, s.starts_at_utc
    FROM slots AS s JOIN appointments AS a ON a.slot_id = s.id
    WHERE a.cancelled_at_utc IS NULL;

-- A committed cursor lets the dashboard recover when an SSE connection drops.
CREATE TABLE schedule_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('slot_added', 'booked', 'cancelled')),
    slot_id INTEGER NOT NULL REFERENCES slots(id) ON DELETE RESTRICT
) STRICT;

CREATE TRIGGER slot_added AFTER INSERT ON slots BEGIN
    INSERT INTO schedule_events(kind, slot_id) VALUES ('slot_added', NEW.id);
END;

CREATE TRIGGER appointment_must_start_active BEFORE INSERT ON appointments
WHEN NEW.cancelled_at_utc IS NOT NULL BEGIN
    SELECT RAISE(ABORT, 'new appointment must be active');
END;

CREATE TRIGGER booking_before_slot BEFORE INSERT ON appointments
WHEN NEW.booked_at_utc >= (SELECT starts_at_utc FROM slots WHERE id = NEW.slot_id) BEGIN
    SELECT RAISE(ABORT, 'booking must precede the slot');
END;

CREATE TRIGGER appointment_booked AFTER INSERT ON appointments BEGIN
    INSERT INTO schedule_events(kind, slot_id) VALUES ('booked', NEW.slot_id);
END;

-- One legal transition keeps retries and history tied to the original slot and caller.
CREATE TRIGGER appointment_only_cancels BEFORE UPDATE ON appointments
WHEN OLD.cancelled_at_utc IS NOT NULL OR NEW.cancelled_at_utc IS NULL
    OR NEW.id IS NOT OLD.id OR NEW.slot_id IS NOT OLD.slot_id
    OR NEW.phone_digest IS NOT OLD.phone_digest OR NEW.patient_name IS NOT OLD.patient_name
    OR NEW.booking_request_id IS NOT OLD.booking_request_id
    OR NEW.booked_at_utc IS NOT OLD.booked_at_utc BEGIN
    SELECT RAISE(ABORT, 'appointment only supports cancellation');
END;

CREATE TRIGGER appointment_cancelled AFTER UPDATE ON appointments BEGIN
    INSERT INTO schedule_events(kind, slot_id) VALUES ('cancelled', NEW.slot_id);
END;

CREATE TRIGGER preserve_appointment_history BEFORE DELETE ON appointments BEGIN
    SELECT RAISE(ABORT, 'cancel appointment to release slot');
END;

CREATE TRIGGER fixed_slot_identity BEFORE UPDATE ON slots BEGIN
    SELECT RAISE(ABORT, 'published slot is immutable');
END;
