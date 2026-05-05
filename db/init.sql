-- =============================================================================
-- PSS CORE DATABASE SCHEMA
-- PostgreSQL 15 - Optimized for concurrency and ACID transactions
-- =============================================================================

-- Enable UUID extension
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- =============================================================================
-- ENUM TYPES
-- =============================================================================

CREATE TYPE trip_type AS ENUM ('OW', 'RT', 'MC');
CREATE TYPE pnr_status AS ENUM ('HELD', 'CONFIRMED', 'TICKETED', 'CANCELLED', 'EXPIRED');
CREATE TYPE passenger_type AS ENUM ('ADT', 'CHD', 'INF');
CREATE TYPE booking_status AS ENUM ('HELD', 'CONFIRMED', 'CANCELLED', 'TICKETED');
CREATE TYPE payment_status AS ENUM ('PENDING', 'SUCCESS', 'FAILED', 'REFUNDED', 'CANCELLED');
CREATE TYPE ticket_status AS ENUM ('ISSUED', 'USED', 'CANCELLED', 'REFUNDED', 'VOID');
CREATE TYPE cabin_class AS ENUM ('Economy', 'PremiumEconomy', 'Business', 'First');
CREATE TYPE seat_status AS ENUM ('AVAILABLE', 'LOCKED', 'OCCUPIED', 'BLOCKED');
CREATE TYPE gender AS ENUM ('M', 'F', 'U');

-- =============================================================================
-- AIRPORTS TABLE (reference data)
-- =============================================================================

CREATE TABLE airports (
    iata_code   CHAR(3)      PRIMARY KEY,
    icao_code   CHAR(4),
    name        VARCHAR(100) NOT NULL,
    city        VARCHAR(100) NOT NULL,
    country     CHAR(2)      NOT NULL,
    timezone    VARCHAR(50)  NOT NULL DEFAULT 'UTC',
    latitude    NUMERIC(9,6),
    longitude   NUMERIC(9,6),
    created_at  TIMESTAMP    NOT NULL DEFAULT NOW()
);

-- =============================================================================
-- AIRCRAFT TABLE (reference data)
-- =============================================================================

CREATE TABLE aircraft (
    id              SERIAL       PRIMARY KEY,
    iata_code       CHAR(3)      UNIQUE NOT NULL,
    icao_code       CHAR(4),
    name            VARCHAR(100) NOT NULL,
    total_seats     INT          NOT NULL,
    economy_seats   INT          NOT NULL DEFAULT 0,
    business_seats  INT          NOT NULL DEFAULT 0,
    first_seats     INT          NOT NULL DEFAULT 0,
    created_at      TIMESTAMP    NOT NULL DEFAULT NOW()
);

-- =============================================================================
-- FLIGHTS TABLE (inventory)
-- =============================================================================

CREATE TABLE flights (
    id                  SERIAL          PRIMARY KEY,
    flight_number       VARCHAR(10)     NOT NULL,
    airline_code        CHAR(2)         NOT NULL,
    origin              CHAR(3)         NOT NULL REFERENCES airports(iata_code),
    destination         CHAR(3)         NOT NULL REFERENCES airports(iata_code),
    departure_time      TIMESTAMPTZ     NOT NULL,
    arrival_time        TIMESTAMPTZ     NOT NULL,
    aircraft_id         INT             REFERENCES aircraft(id),
    status              VARCHAR(20)     NOT NULL DEFAULT 'SCHEDULED',
    -- Inventory per cabin class
    eco_capacity        INT             NOT NULL DEFAULT 0,
    eco_available       INT             NOT NULL DEFAULT 0,
    eco_base_price      NUMERIC(10,2)   NOT NULL DEFAULT 0,
    biz_capacity        INT             NOT NULL DEFAULT 0,
    biz_available       INT             NOT NULL DEFAULT 0,
    biz_base_price      NUMERIC(10,2)   NOT NULL DEFAULT 0,
    first_capacity      INT             NOT NULL DEFAULT 0,
    first_available     INT             NOT NULL DEFAULT 0,
    first_base_price    NUMERIC(10,2)   NOT NULL DEFAULT 0,
    created_at          TIMESTAMP       NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMP       NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_departure_before_arrival CHECK (departure_time < arrival_time),
    CONSTRAINT chk_eco_available CHECK (eco_available >= 0 AND eco_available <= eco_capacity),
    CONSTRAINT chk_biz_available CHECK (biz_available >= 0 AND biz_available <= biz_capacity),
    CONSTRAINT chk_first_available CHECK (first_available >= 0 AND first_available <= first_capacity)
);

CREATE UNIQUE INDEX idx_flights_number_departure ON flights(flight_number, departure_time);
CREATE INDEX idx_flights_origin_dest ON flights(origin, destination, departure_time);
CREATE INDEX idx_flights_departure ON flights(departure_time);

-- =============================================================================
-- FARE RULES TABLE
-- =============================================================================

CREATE TABLE fare_rules (
    id                  SERIAL          PRIMARY KEY,
    fare_class          CHAR(1)         NOT NULL,  -- Y, Q, K, J, C, F, etc.
    cabin_class         cabin_class     NOT NULL,
    airline_code        CHAR(2)         NOT NULL,
    refundable          BOOLEAN         NOT NULL DEFAULT FALSE,
    change_fee          NUMERIC(8,2)    NOT NULL DEFAULT 0,
    no_show_fee         NUMERIC(8,2)    NOT NULL DEFAULT 0,
    baggage_allowance   INT             NOT NULL DEFAULT 1,  -- number of bags
    baggage_weight_kg   INT             NOT NULL DEFAULT 23, -- kg per bag
    advance_purchase    INT             NOT NULL DEFAULT 0,  -- days before departure
    min_stay            INT             NOT NULL DEFAULT 0,  -- days minimum stay
    max_stay            INT             NOT NULL DEFAULT 365,
    child_discount_pct  NUMERIC(5,2)   NOT NULL DEFAULT 0,
    infant_flat_fee     NUMERIC(8,2)   NOT NULL DEFAULT 0,
    description         TEXT,
    created_at          TIMESTAMP       NOT NULL DEFAULT NOW(),
    UNIQUE (fare_class, cabin_class, airline_code)
);

-- =============================================================================
-- USERS TABLE (for authentication)
-- =============================================================================

CREATE TABLE users (
    id              UUID            PRIMARY KEY DEFAULT uuid_generate_v4(),
    email           VARCHAR(255)    UNIQUE NOT NULL,
    username        VARCHAR(100)    UNIQUE NOT NULL,
    hashed_password VARCHAR(255)    NOT NULL,
    is_active       BOOLEAN         NOT NULL DEFAULT TRUE,
    is_admin        BOOLEAN         NOT NULL DEFAULT FALSE,
    full_name       VARCHAR(200),
    agency_code     VARCHAR(20),
    created_at      TIMESTAMP       NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMP       NOT NULL DEFAULT NOW(),
    last_login      TIMESTAMP
);

CREATE INDEX idx_users_email ON users(email);

-- =============================================================================
-- PNR TABLE (central entity)
-- =============================================================================

CREATE TABLE pnr (
    id                  SERIAL          PRIMARY KEY,
    pnr_code            VARCHAR(10)     UNIQUE NOT NULL,
    user_id             UUID            REFERENCES users(id),
    type_trip           trip_type       NOT NULL,
    status              pnr_status      NOT NULL DEFAULT 'HELD',
    cabin_class         cabin_class     NOT NULL DEFAULT 'Economy',
    currency            CHAR(3)         NOT NULL DEFAULT 'EUR',
    base_amount         NUMERIC(12,2)   NOT NULL DEFAULT 0,
    tax_amount          NUMERIC(12,2)   NOT NULL DEFAULT 0,
    total_amount        NUMERIC(12,2)   NOT NULL DEFAULT 0,
    -- Hold / Expiry
    hold_expires_at     TIMESTAMPTZ,
    confirmed_at        TIMESTAMPTZ,
    ticketed_at         TIMESTAMPTZ,
    cancelled_at        TIMESTAMPTZ,
    cancellation_reason TEXT,
    -- Metadata
    created_at          TIMESTAMP       NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMP       NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_pnr_amounts CHECK (base_amount >= 0 AND tax_amount >= 0 AND total_amount >= 0)
);

CREATE INDEX idx_pnr_code ON pnr(pnr_code);
CREATE INDEX idx_pnr_status ON pnr(status);
CREATE INDEX idx_pnr_user ON pnr(user_id);
CREATE INDEX idx_pnr_expires ON pnr(hold_expires_at) WHERE status = 'HELD';

-- =============================================================================
-- PASSENGERS TABLE
-- =============================================================================

CREATE TABLE passengers (
    id                  SERIAL          PRIMARY KEY,
    pnr_id              INT             NOT NULL REFERENCES pnr(id) ON DELETE CASCADE,
    first_name          VARCHAR(100)    NOT NULL,
    last_name           VARCHAR(100)    NOT NULL,
    passenger_type      passenger_type  NOT NULL,
    date_of_birth       DATE            NOT NULL,
    gender              gender          NOT NULL DEFAULT 'U',
    nationality         CHAR(2),
    -- Document
    passport_number     VARCHAR(30),
    passport_expiry     DATE,
    passport_country    CHAR(2),
    -- For INF: link to parent ADT
    associated_adult_id INT             REFERENCES passengers(id),
    -- Frequent flyer
    ffp_number          VARCHAR(30),
    ffp_airline         CHAR(2),
    -- Contact
    email               VARCHAR(255),
    phone               VARCHAR(30),
    created_at          TIMESTAMP       NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMP       NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_passenger_inf CHECK (
        (passenger_type = 'INF' AND associated_adult_id IS NOT NULL) OR
        (passenger_type != 'INF')
    )
);

CREATE INDEX idx_passengers_pnr ON passengers(pnr_id);
CREATE INDEX idx_passengers_type ON passengers(pnr_id, passenger_type);

-- =============================================================================
-- BOOKING ITEMS (flight segments per pnr)
-- =============================================================================

CREATE TABLE booking_items (
    id                  SERIAL          PRIMARY KEY,
    pnr_id              INT             NOT NULL REFERENCES pnr(id) ON DELETE CASCADE,
    passenger_id        INT             NOT NULL REFERENCES passengers(id) ON DELETE CASCADE,
    flight_id           INT             NOT NULL REFERENCES flights(id),
    segment_index       SMALLINT        NOT NULL DEFAULT 0,  -- 0=first leg, 1=return, etc.
    cabin_class         cabin_class     NOT NULL,
    fare_class          CHAR(1)         NOT NULL DEFAULT 'Y',
    fare_rule_id        INT             REFERENCES fare_rules(id),
    origin              CHAR(3)         NOT NULL,
    destination         CHAR(3)         NOT NULL,
    departure_time      TIMESTAMPTZ     NOT NULL,
    arrival_time        TIMESTAMPTZ     NOT NULL,
    fare_amount         NUMERIC(10,2)   NOT NULL DEFAULT 0,
    tax_amount          NUMERIC(10,2)   NOT NULL DEFAULT 0,
    total_amount        NUMERIC(10,2)   NOT NULL DEFAULT 0,
    status              booking_status  NOT NULL DEFAULT 'HELD',
    created_at          TIMESTAMP       NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMP       NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_booking_items_pnr ON booking_items(pnr_id);
CREATE INDEX idx_booking_items_passenger ON booking_items(passenger_id);
CREATE INDEX idx_booking_items_flight ON booking_items(flight_id);
CREATE UNIQUE INDEX idx_booking_items_unique ON booking_items(pnr_id, passenger_id, flight_id, segment_index);

-- =============================================================================
-- SEAT MAP TABLE (aircraft cabin layout)
-- =============================================================================

CREATE TABLE seats (
    id              SERIAL          PRIMARY KEY,
    flight_id       INT             NOT NULL REFERENCES flights(id) ON DELETE CASCADE,
    seat_number     VARCHAR(5)      NOT NULL,
    row_number      INT             NOT NULL,
    seat_letter     CHAR(1)         NOT NULL,
    cabin_class     cabin_class     NOT NULL,
    is_window       BOOLEAN         NOT NULL DEFAULT FALSE,
    is_aisle        BOOLEAN         NOT NULL DEFAULT FALSE,
    is_middle       BOOLEAN         NOT NULL DEFAULT FALSE,
    is_extra_legroom BOOLEAN        NOT NULL DEFAULT FALSE,
    is_blocked      BOOLEAN         NOT NULL DEFAULT FALSE,
    status          seat_status     NOT NULL DEFAULT 'AVAILABLE',
    locked_by_pnr   VARCHAR(10),    -- PNR holding this seat (Redis sync)
    locked_until    TIMESTAMPTZ,
    created_at      TIMESTAMP       NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMP       NOT NULL DEFAULT NOW(),
    UNIQUE (flight_id, seat_number)
);

CREATE INDEX idx_seats_flight ON seats(flight_id);
CREATE INDEX idx_seats_status ON seats(flight_id, status);

-- =============================================================================
-- SEAT ASSIGNMENTS
-- =============================================================================

CREATE TABLE seat_assignments (
    id                  SERIAL          PRIMARY KEY,
    booking_item_id     INT             NOT NULL REFERENCES booking_items(id) ON DELETE CASCADE,
    seat_id             INT             NOT NULL REFERENCES seats(id),
    pnr_id              INT             NOT NULL REFERENCES pnr(id) ON DELETE CASCADE,
    passenger_id        INT             NOT NULL REFERENCES passengers(id),
    status              seat_status     NOT NULL DEFAULT 'LOCKED',
    assigned_at         TIMESTAMP       NOT NULL DEFAULT NOW(),
    released_at         TIMESTAMP,
    UNIQUE (seat_id, pnr_id)  -- One seat per PNR booking
);

CREATE INDEX idx_seat_assign_booking ON seat_assignments(booking_item_id);
CREATE INDEX idx_seat_assign_pnr ON seat_assignments(pnr_id);

-- =============================================================================
-- PAYMENTS TABLE
-- =============================================================================

CREATE TABLE payments (
    id                      SERIAL          PRIMARY KEY,
    pnr_id                  INT             NOT NULL REFERENCES pnr(id) ON DELETE CASCADE,
    payment_provider        VARCHAR(50)     NOT NULL DEFAULT 'stripe',
    provider_payment_id     VARCHAR(100)    UNIQUE,
    provider_intent_id      VARCHAR(100)    UNIQUE,
    idempotency_key         VARCHAR(255)    UNIQUE,
    amount                  NUMERIC(12,2)   NOT NULL,
    currency                CHAR(3)         NOT NULL DEFAULT 'EUR',
    payment_method          VARCHAR(50),    -- card, bank_transfer, etc.
    status                  payment_status  NOT NULL DEFAULT 'PENDING',
    failure_code            VARCHAR(50),
    failure_message         TEXT,
    metadata                JSONB           NOT NULL DEFAULT '{}',
    webhook_received_at     TIMESTAMP,
    refunded_amount         NUMERIC(12,2)   NOT NULL DEFAULT 0,
    created_at              TIMESTAMP       NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMP       NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_payment_amount CHECK (amount > 0),
    CONSTRAINT chk_refund_amount CHECK (refunded_amount >= 0 AND refunded_amount <= amount)
);

CREATE INDEX idx_payments_pnr ON payments(pnr_id);
CREATE INDEX idx_payments_status ON payments(status);
CREATE INDEX idx_payments_provider_id ON payments(provider_payment_id);
CREATE INDEX idx_payments_idempotency ON payments(idempotency_key);

-- =============================================================================
-- TICKETS TABLE
-- =============================================================================

CREATE TABLE tickets (
    id              SERIAL          PRIMARY KEY,
    pnr_id          INT             NOT NULL REFERENCES pnr(id) ON DELETE CASCADE,
    passenger_id    INT             NOT NULL REFERENCES passengers(id),
    booking_item_id INT             NOT NULL REFERENCES booking_items(id),
    payment_id      INT             REFERENCES payments(id),
    ticket_number   VARCHAR(25)     UNIQUE NOT NULL,
    coupon_number   SMALLINT        NOT NULL DEFAULT 1,  -- leg number in multi-segment
    status          ticket_status   NOT NULL DEFAULT 'ISSUED',
    issued_at       TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    voided_at       TIMESTAMPTZ,
    used_at         TIMESTAMPTZ,
    refunded_at     TIMESTAMPTZ,
    created_at      TIMESTAMP       NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_tickets_pnr ON tickets(pnr_id);
CREATE INDEX idx_tickets_passenger ON tickets(passenger_id);
CREATE INDEX idx_tickets_number ON tickets(ticket_number);

-- =============================================================================
-- IDEMPOTENCY KEYS TABLE
-- =============================================================================

CREATE TABLE idempotency_keys (
    id              SERIAL          PRIMARY KEY,
    key             VARCHAR(255)    UNIQUE NOT NULL,
    request_hash    VARCHAR(64)     NOT NULL,
    endpoint        VARCHAR(100)    NOT NULL,
    response_code   INT,
    response_body   JSONB,
    user_id         UUID,
    created_at      TIMESTAMP       NOT NULL DEFAULT NOW(),
    expires_at      TIMESTAMP       NOT NULL DEFAULT (NOW() + INTERVAL '24 hours')
);

CREATE INDEX idx_idempotency_key ON idempotency_keys(key);
CREATE INDEX idx_idempotency_expires ON idempotency_keys(expires_at);

-- =============================================================================
-- AUDIT LOG TABLE
-- =============================================================================

CREATE TABLE audit_logs (
    id              BIGSERIAL       PRIMARY KEY,
    entity_type     VARCHAR(50)     NOT NULL,
    entity_id       INT             NOT NULL,
    action          VARCHAR(50)     NOT NULL,
    old_data        JSONB,
    new_data        JSONB,
    user_id         UUID,
    ip_address      INET,
    user_agent      TEXT,
    created_at      TIMESTAMP       NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_audit_entity ON audit_logs(entity_type, entity_id);
CREATE INDEX idx_audit_user ON audit_logs(user_id);
CREATE INDEX idx_audit_created ON audit_logs(created_at);

-- =============================================================================
-- WEBHOOK EVENTS TABLE (for retry & deduplication)
-- =============================================================================

CREATE TABLE webhook_events (
    id              SERIAL          PRIMARY KEY,
    provider        VARCHAR(50)     NOT NULL,
    event_id        VARCHAR(100)    UNIQUE NOT NULL,
    event_type      VARCHAR(100)    NOT NULL,
    payload         JSONB           NOT NULL,
    processed       BOOLEAN         NOT NULL DEFAULT FALSE,
    processed_at    TIMESTAMP,
    retry_count     SMALLINT        NOT NULL DEFAULT 0,
    error_message   TEXT,
    created_at      TIMESTAMP       NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_webhook_events_id ON webhook_events(event_id);
CREATE INDEX idx_webhook_events_processed ON webhook_events(processed, created_at);

-- =============================================================================
-- FUNCTIONS & TRIGGERS
-- =============================================================================

-- Auto-update updated_at timestamp
CREATE OR REPLACE FUNCTION update_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Apply to relevant tables
CREATE TRIGGER trg_pnr_updated_at
    BEFORE UPDATE ON pnr
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

CREATE TRIGGER trg_flights_updated_at
    BEFORE UPDATE ON flights
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

CREATE TRIGGER trg_seats_updated_at
    BEFORE UPDATE ON seats
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

CREATE TRIGGER trg_payments_updated_at
    BEFORE UPDATE ON payments
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

CREATE TRIGGER trg_booking_items_updated_at
    BEFORE UPDATE ON booking_items
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- PNR status audit trigger
CREATE OR REPLACE FUNCTION audit_pnr_status_change()
RETURNS TRIGGER AS $$
BEGIN
    IF OLD.status <> NEW.status THEN
        INSERT INTO audit_logs(entity_type, entity_id, action, old_data, new_data)
        VALUES (
            'pnr', NEW.id,
            'STATUS_CHANGE',
            jsonb_build_object('status', OLD.status),
            jsonb_build_object('status', NEW.status)
        );
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_pnr_audit_status
    AFTER UPDATE ON pnr
    FOR EACH ROW EXECUTE FUNCTION audit_pnr_status_change();

-- Flight inventory update function (atomic decrement)
CREATE OR REPLACE FUNCTION decrement_seat_inventory(
    p_flight_id INT,
    p_cabin_class cabin_class,
    p_count INT DEFAULT 1
)
RETURNS BOOLEAN AS $$
DECLARE
    v_available INT;
BEGIN
    -- Lock row for update (prevents race conditions)
    CASE p_cabin_class
        WHEN 'Economy' THEN
            SELECT eco_available INTO v_available FROM flights WHERE id = p_flight_id FOR UPDATE;
            IF v_available < p_count THEN RETURN FALSE; END IF;
            UPDATE flights SET eco_available = eco_available - p_count WHERE id = p_flight_id;
        WHEN 'PremiumEconomy' THEN
            SELECT eco_available INTO v_available FROM flights WHERE id = p_flight_id FOR UPDATE;
            IF v_available < p_count THEN RETURN FALSE; END IF;
            UPDATE flights SET eco_available = eco_available - p_count WHERE id = p_flight_id;
        WHEN 'Business' THEN
            SELECT biz_available INTO v_available FROM flights WHERE id = p_flight_id FOR UPDATE;
            IF v_available < p_count THEN RETURN FALSE; END IF;
            UPDATE flights SET biz_available = biz_available - p_count WHERE id = p_flight_id;
        WHEN 'First' THEN
            SELECT first_available INTO v_available FROM flights WHERE id = p_flight_id FOR UPDATE;
            IF v_available < p_count THEN RETURN FALSE; END IF;
            UPDATE flights SET first_available = first_available - p_count WHERE id = p_flight_id;
    END CASE;
    RETURN TRUE;
END;
$$ LANGUAGE plpgsql;

-- =============================================================================
-- SEED DATA (Sample data for development)
-- =============================================================================

-- Airports
INSERT INTO airports (iata_code, icao_code, name, city, country, timezone) VALUES
    ('CDG', 'LFPG', 'Charles de Gaulle Airport', 'Paris', 'FR', 'Europe/Paris'),
    ('JFK', 'KJFK', 'John F. Kennedy International', 'New York', 'US', 'America/New_York'),
    ('LHR', 'EGLL', 'Heathrow Airport', 'London', 'GB', 'Europe/London'),
    ('DXB', 'OMDB', 'Dubai International Airport', 'Dubai', 'AE', 'Asia/Dubai'),
    ('NBO', 'HKJK', 'Jomo Kenyatta International', 'Nairobi', 'KE', 'Africa/Nairobi'),
    ('CMN', 'GMMN', 'Mohammed V International', 'Casablanca', 'MA', 'Africa/Casablanca')
ON CONFLICT DO NOTHING;

-- Aircraft
INSERT INTO aircraft (iata_code, icao_code, name, total_seats, economy_seats, business_seats, first_seats) VALUES
    ('777', 'B777', 'Boeing 777-300ER', 396, 340, 48, 8),
    ('788', 'B788', 'Boeing 787-9 Dreamliner', 296, 246, 42, 8),
    ('320', 'A320', 'Airbus A320', 180, 160, 20, 0)
ON CONFLICT DO NOTHING;

-- Fare rules
INSERT INTO fare_rules (fare_class, cabin_class, airline_code, refundable, change_fee, baggage_allowance, baggage_weight_kg, child_discount_pct, infant_flat_fee) VALUES
    ('Y', 'Economy', 'AF', TRUE,  50.00, 1, 23, 33.00, 80.00),
    ('Q', 'Economy', 'AF', FALSE, 150.00, 1, 23, 33.00, 80.00),
    ('K', 'Economy', 'AF', FALSE, 250.00, 1, 23, 33.00, 80.00),
    ('J', 'Business', 'AF', TRUE,  0.00,  2, 32, 25.00, 80.00),
    ('C', 'Business', 'AF', TRUE,  100.00, 2, 32, 25.00, 80.00),
    ('F', 'First',    'AF', TRUE,  0.00,  3, 32, 10.00, 80.00)
ON CONFLICT DO NOTHING;

-- Sample flights (next 30 days from NOW)
INSERT INTO flights (flight_number, airline_code, origin, destination, departure_time, arrival_time, aircraft_id,
                     eco_capacity, eco_available, eco_base_price, biz_capacity, biz_available, biz_base_price)
VALUES
    ('AF001', 'AF', 'CDG', 'JFK', NOW() + INTERVAL '2 days', NOW() + INTERVAL '2 days 8 hours', 1,
     340, 280, 450.00, 48, 45, 2200.00),
    ('AF002', 'AF', 'JFK', 'CDG', NOW() + INTERVAL '16 days', NOW() + INTERVAL '16 days 7 hours', 1,
     340, 310, 420.00, 48, 46, 2100.00),
    ('AF010', 'AF', 'CDG', 'DXB', NOW() + INTERVAL '5 days', NOW() + INTERVAL '5 days 6 hours', 2,
     246, 220, 380.00, 42, 38, 1800.00),
    ('AF011', 'AF', 'CDG', 'NBO', NOW() + INTERVAL '7 days', NOW() + INTERVAL '7 days 9 hours', 2,
     246, 200, 520.00, 42, 35, 2500.00)
ON CONFLICT DO NOTHING;

-- Admin user (password: admin123 - CHANGE IN PRODUCTION)
INSERT INTO users (email, username, hashed_password, is_admin, full_name) VALUES
    ('admin@pss.local', 'admin',
     crypt('admin123', gen_salt('bf')),
     TRUE, 'PSS Administrator')
ON CONFLICT DO NOTHING;
