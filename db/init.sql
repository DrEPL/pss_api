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
    id                  SERIAL       PRIMARY KEY,
    iata_code           CHAR(3)      UNIQUE NOT NULL,
    icao_code           CHAR(4),
    name                VARCHAR(100) NOT NULL,
    total_seats         INT          NOT NULL,
    economy_seats       INT          NOT NULL DEFAULT 0,
    premium_eco_seats   INT          NOT NULL DEFAULT 0,
    business_seats      INT          NOT NULL DEFAULT 0,
    first_seats         INT          NOT NULL DEFAULT 0,
    created_at          TIMESTAMP    NOT NULL DEFAULT NOW()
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
    eco_capacity            INT             NOT NULL DEFAULT 0,
    eco_available           INT             NOT NULL DEFAULT 0,
    eco_base_price          NUMERIC(12,2)   NOT NULL DEFAULT 0,
    premium_eco_capacity    INT             NOT NULL DEFAULT 0,
    premium_eco_available   INT             NOT NULL DEFAULT 0,
    premium_eco_base_price  NUMERIC(12,2)   NOT NULL DEFAULT 0,
    biz_capacity            INT             NOT NULL DEFAULT 0,
    biz_available           INT             NOT NULL DEFAULT 0,
    biz_base_price          NUMERIC(12,2)   NOT NULL DEFAULT 0,
    first_capacity          INT             NOT NULL DEFAULT 0,
    first_available         INT             NOT NULL DEFAULT 0,
    first_base_price        NUMERIC(12,2)   NOT NULL DEFAULT 0,
    created_at              TIMESTAMP       NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMP       NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_departure_before_arrival CHECK (departure_time < arrival_time),
    CONSTRAINT chk_eco_available     CHECK (eco_available >= 0 AND eco_available <= eco_capacity),
    CONSTRAINT chk_premium_available CHECK (premium_eco_available >= 0 AND premium_eco_available <= premium_eco_capacity),
    CONSTRAINT chk_biz_available     CHECK (biz_available >= 0 AND biz_available <= biz_capacity),
    CONSTRAINT chk_first_available   CHECK (first_available >= 0 AND first_available <= first_capacity)
);

CREATE UNIQUE INDEX idx_flights_number_departure ON flights(flight_number, departure_time);
CREATE INDEX idx_flights_origin_dest ON flights(origin, destination, departure_time);
CREATE INDEX idx_flights_departure ON flights(departure_time);

-- =============================================================================
-- FARE RULES TABLE
-- =============================================================================

CREATE TABLE fare_rules (
    id                              SERIAL          PRIMARY KEY,
    -- Identifiants tarifaires
    name                            VARCHAR(100)    NOT NULL,           -- Nom commercial (ex: "Economy Basic", "Business Flex")
    fare_class                      CHAR(1)         NOT NULL,           -- Lettre IATA : Y, Q, K, W, J, C, F
    cabin_class                     cabin_class     NOT NULL,
    airline_code                    CHAR(2)         NOT NULL,
    -- Remboursabilité
    refundable                      BOOLEAN         NOT NULL DEFAULT FALSE,
    cancellation_fee_before_dept    NUMERIC(10,2)   NOT NULL DEFAULT 0, -- Pénalité annulation avant départ (XOF)
    cancellation_fee_after_dept     NUMERIC(10,2)   NOT NULL DEFAULT 0, -- Pénalité annulation après départ (XOF)
    no_show_fee                     NUMERIC(10,2)   NOT NULL DEFAULT 0, -- Pénalité no-show (XOF)
    -- Modifiabilité
    changeable                      BOOLEAN         NOT NULL DEFAULT FALSE,
    change_fee_before_dept          NUMERIC(10,2)   NOT NULL DEFAULT 0, -- Pénalité changement avant départ (XOF)
    change_fee_after_dept           NUMERIC(10,2)   NOT NULL DEFAULT 0, -- Pénalité changement après départ (XOF)
    -- Bagages
    cabin_baggage_kg                INT             NOT NULL DEFAULT 7,  -- Bagage cabine en kg
    checked_bags                    INT             NOT NULL DEFAULT 0,  -- Nombre de bagages en soute inclus
    baggage_weight_kg               INT             NOT NULL DEFAULT 23, -- Poids max par bagage en soute (kg)
    -- Conditions de séjour & achat
    advance_purchase_days           INT             NOT NULL DEFAULT 0,  -- Jours d'achat anticipé requis
    min_stay_days                   INT             NOT NULL DEFAULT 0,  -- Séjour minimum (jours)
    max_stay_days                   INT             NOT NULL DEFAULT 365,-- Séjour maximum (jours)
    -- Avantages inclus
    free_seat_selection             BOOLEAN         NOT NULL DEFAULT FALSE,
    priority_boarding               BOOLEAN         NOT NULL DEFAULT FALSE,
    lounge_access                   BOOLEAN         NOT NULL DEFAULT FALSE,
    is_upgradeable                  BOOLEAN         NOT NULL DEFAULT FALSE, -- Peut être surclassé
    mileage_accrual_pct             INT             NOT NULL DEFAULT 50,  -- % de miles gagnés
    -- Tarifs passagers
    child_discount_pct              NUMERIC(5,2)    NOT NULL DEFAULT 33.00,
    infant_flat_fee                 NUMERIC(10,2)   NOT NULL DEFAULT 52000,
    -- Description
    conditions_summary              TEXT,           -- Résumé conditions en langage naturel
    created_at                      TIMESTAMP       NOT NULL DEFAULT NOW(),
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
    currency            CHAR(3)         NOT NULL DEFAULT 'XOF',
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
    CASE p_cabin_class
        WHEN 'Economy' THEN
            SELECT eco_available INTO v_available FROM flights WHERE id = p_flight_id FOR UPDATE;
            IF v_available < p_count THEN RETURN FALSE; END IF;
            UPDATE flights SET eco_available = eco_available - p_count WHERE id = p_flight_id;
        WHEN 'PremiumEconomy' THEN
            SELECT premium_eco_available INTO v_available FROM flights WHERE id = p_flight_id FOR UPDATE;
            IF v_available < p_count THEN RETURN FALSE; END IF;
            UPDATE flights SET premium_eco_available = premium_eco_available - p_count WHERE id = p_flight_id;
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
-- SEAT GENERATION FUNCTION
-- Génère automatiquement le plan de sièges d'un vol depuis la config aircraft
-- Ordre physique cabin : First → Business → PremiumEconomy → Economy
-- =============================================================================

CREATE OR REPLACE FUNCTION generate_seats_for_flight(p_flight_id INT)
RETURNS INT AS $$
DECLARE
    v_eco_cap       INT;
    v_premium_cap   INT;
    v_biz_cap       INT;
    v_first_cap     INT;
    v_count         INT := 0;
    v_row           INT;
    v_letter        TEXT;
    v_start_row     INT := 1;
    v_end_row       INT;
    v_eco_letters   TEXT[] := ARRAY['A','B','C','D','E','F'];
    v_biz_letters   TEXT[] := ARRAY['A','B','C','D'];
    v_first_letters TEXT[] := ARRAY['A','K'];
BEGIN
    SELECT eco_capacity, premium_eco_capacity, biz_capacity, first_capacity
    INTO v_eco_cap, v_premium_cap, v_biz_cap, v_first_cap
    FROM flights WHERE id = p_flight_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Vol % introuvable', p_flight_id;
    END IF;

    -- Idempotent : on réinitialise si des sièges existent déjà
    DELETE FROM seats WHERE flight_id = p_flight_id;

    -- ── FIRST (2 par rangée : A, K) ──────────────────────────────────────────
    IF v_first_cap > 0 THEN
        v_end_row := v_start_row + CEIL(v_first_cap::FLOAT / 2)::INT - 1;
        FOR v_row IN v_start_row .. v_end_row LOOP
            FOREACH v_letter IN ARRAY v_first_letters LOOP
                INSERT INTO seats (flight_id, seat_number, row_number, seat_letter, cabin_class,
                    is_window, is_aisle, is_middle, is_extra_legroom, status)
                VALUES (p_flight_id, v_row::TEXT || v_letter, v_row, v_letter, 'First',
                    TRUE, FALSE, FALSE, TRUE, 'AVAILABLE');
                v_count := v_count + 1;
            END LOOP;
        END LOOP;
        v_start_row := v_end_row + 1;
    END IF;

    -- ── BUSINESS (4 par rangée : A, B, C, D) ─────────────────────────────────
    IF v_biz_cap > 0 THEN
        v_end_row := v_start_row + CEIL(v_biz_cap::FLOAT / 4)::INT - 1;
        FOR v_row IN v_start_row .. v_end_row LOOP
            FOREACH v_letter IN ARRAY v_biz_letters LOOP
                INSERT INTO seats (flight_id, seat_number, row_number, seat_letter, cabin_class,
                    is_window, is_aisle, is_middle, is_extra_legroom, status)
                VALUES (p_flight_id, v_row::TEXT || v_letter, v_row, v_letter, 'Business',
                    v_letter IN ('A','D'), v_letter IN ('B','C'), FALSE,
                    v_row = v_start_row, 'AVAILABLE');
                v_count := v_count + 1;
            END LOOP;
        END LOOP;
        v_start_row := v_end_row + 1;
    END IF;

    -- ── PREMIUM ECONOMY (6 par rangée : A-F) ─────────────────────────────────
    IF v_premium_cap > 0 THEN
        v_end_row := v_start_row + CEIL(v_premium_cap::FLOAT / 6)::INT - 1;
        FOR v_row IN v_start_row .. v_end_row LOOP
            FOREACH v_letter IN ARRAY v_eco_letters LOOP
                INSERT INTO seats (flight_id, seat_number, row_number, seat_letter, cabin_class,
                    is_window, is_aisle, is_middle, is_extra_legroom, status)
                VALUES (p_flight_id, v_row::TEXT || v_letter, v_row, v_letter, 'PremiumEconomy',
                    v_letter IN ('A','F'), v_letter IN ('C','D'), v_letter IN ('B','E'),
                    v_row = v_start_row, 'AVAILABLE');
                v_count := v_count + 1;
            END LOOP;
        END LOOP;
        v_start_row := v_end_row + 1;
    END IF;

    -- ── ECONOMY (6 par rangée : A-F) ─────────────────────────────────────────
    IF v_eco_cap > 0 THEN
        v_end_row := v_start_row + CEIL(v_eco_cap::FLOAT / 6)::INT - 1;
        FOR v_row IN v_start_row .. v_end_row LOOP
            FOREACH v_letter IN ARRAY v_eco_letters LOOP
                INSERT INTO seats (flight_id, seat_number, row_number, seat_letter, cabin_class,
                    is_window, is_aisle, is_middle, is_extra_legroom, status)
                VALUES (p_flight_id, v_row::TEXT || v_letter, v_row, v_letter, 'Economy',
                    v_letter IN ('A','F'), v_letter IN ('C','D'), v_letter IN ('B','E'),
                    v_row IN (v_start_row, v_start_row + 13, v_start_row + 14),
                    'AVAILABLE');
                v_count := v_count + 1;
            END LOOP;
        END LOOP;
    END IF;

    RETURN v_count;
END;
$$ LANGUAGE plpgsql;

-- =============================================================================
-- TRIGGER : génération automatique des sièges à chaque insertion de vol
-- =============================================================================

CREATE OR REPLACE FUNCTION trigger_generate_seats()
RETURNS TRIGGER AS $$
BEGIN
    PERFORM generate_seats_for_flight(NEW.id);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_flights_auto_seats
    AFTER INSERT ON flights
    FOR EACH ROW EXECUTE FUNCTION trigger_generate_seats();

-- =============================================================================
-- SEED DATA (Sample data for development)
-- =============================================================================

-- Airports (hubs africains + européens + moyen-orient)
INSERT INTO airports (iata_code, icao_code, name, city, country, timezone) VALUES
    -- Europe / Moyen-Orient
    ('CDG', 'LFPG', 'Charles de Gaulle Airport',          'Paris',         'FR', 'Europe/Paris'),
    ('JFK', 'KJFK', 'John F. Kennedy International',      'New York',      'US', 'America/New_York'),
    ('LHR', 'EGLL', 'Heathrow Airport',                   'London',        'GB', 'Europe/London'),
    ('DXB', 'OMDB', 'Dubai International Airport',        'Dubai',         'AE', 'Asia/Dubai'),
    -- Afrique du Nord
    ('CMN', 'GMMN', 'Mohammed V International',           'Casablanca',    'MA', 'Africa/Casablanca'),
    ('CAI', 'HECA', 'Cairo International Airport',        'Cairo',         'EG', 'Africa/Cairo'),
    ('ALG', 'DAAG', 'Houari Boumediene Airport',          'Alger',         'DZ', 'Africa/Algiers'),
    ('TUN', 'DTTA', 'Tunis-Carthage International',       'Tunis',         'TN', 'Africa/Tunis'),
    -- Afrique de l''Ouest
    ('DKR', 'GOBD', 'Blaise Diagne International',        'Dakar',         'SN', 'Africa/Dakar'),
    ('ABJ', 'DIAP', 'Félix Houphouët-Boigny Intl',      'Abidjan',       'CI', 'Africa/Abidjan'),
    ('ACC', 'DGAA', 'Kotoka International Airport',       'Accra',         'GH', 'Africa/Accra'),
    ('LOS', 'DNMM', 'Murtala Muhammed International',    'Lagos',         'NG', 'Africa/Lagos'),
    ('LFW', 'DXXX', 'Gnasingbé Eyadéma International',  'Lomé',          'TG', 'Africa/Lome'),
    ('OUA', 'DFFD', 'Ouagadougou Airport',                'Ouagadougou',   'BF', 'Africa/Ouagadougou'),
    ('BKO', 'GABS', 'Modibo Keïta International',        'Bamako',        'ML', 'Africa/Bamako'),
    ('COO', 'DBBB', 'Cadjehoun Airport',                  'Cotonou',       'BJ', 'Africa/Porto-Novo'),
    -- Afrique Centrale
    ('DLA', 'FKKD', 'Douala International Airport',       'Douala',        'CM', 'Africa/Douala'),
    ('LBV', 'FOOL', 'Léon-Mba International Airport',    'Libreville',    'GA', 'Africa/Libreville'),
    ('NSI', 'FKYS', 'Yaoundé Nsimalen International',    'Yaoundé',       'CM', 'Africa/Douala'),
    -- Afrique de l''Est
    ('NBO', 'HKJK', 'Jomo Kenyatta International',        'Nairobi',       'KE', 'Africa/Nairobi'),
    ('ADD', 'HAAB', 'Bole International Airport',         'Addis Abeba',   'ET', 'Africa/Addis_Ababa'),
    ('KGL', 'HRYR', 'Kigali International Airport',       'Kigali',        'RW', 'Africa/Kigali'),
    ('DAR', 'HTDA', 'Julius Nyerere International',       'Dar es Salaam', 'TZ', 'Africa/Dar_es_Salaam'),
    ('EBB', 'HUEN', 'Entebbe International Airport',      'Entebbe',       'UG', 'Africa/Kampala'),
    -- Afrique Australe
    ('JNB', 'FAOR', 'O.R. Tambo International Airport',  'Johannesburg',  'ZA', 'Africa/Johannesburg')
ON CONFLICT DO NOTHING;

-- Aircraft (régionaux + long-courriers africains)
INSERT INTO aircraft (iata_code, icao_code, name, total_seats, economy_seats, premium_eco_seats, business_seats, first_seats) VALUES
    ('777', 'B777', 'Boeing 777-300ER',          396, 298, 42, 48,  8),
    ('788', 'B788', 'Boeing 787-9 Dreamliner',   296, 216, 30, 42,  8),
    ('320', 'A320', 'Airbus A320',               180, 148, 12, 20,  0),
    ('738', 'B738', 'Boeing 737-800',            189, 162,  0, 12,  0),
    ('333', 'A333', 'Airbus A330-300',           290, 238, 30, 22,  0),
    ('223', 'BCS3', 'Airbus A220-300',           130, 110,  0, 20,  0),
    ('E90', 'E190', 'Embraer 190',               100,  84,  0, 16,  0)
ON CONFLICT DO NOTHING;

-- =============================================================================
-- FARE RULES SEED DATA
-- Tarifs réalistes en XOF pour compagnies africaines et européennes
-- Structure : name, fare_class, cabin_class, airline_code,
--             refundable, cancellation_fee_before_dept, cancellation_fee_after_dept, no_show_fee,
--             changeable, change_fee_before_dept, change_fee_after_dept,
--             cabin_baggage_kg, checked_bags, baggage_weight_kg,
--             advance_purchase_days, min_stay_days, max_stay_days,
--             free_seat_selection, priority_boarding, lounge_access, is_upgradeable, mileage_accrual_pct,
--             child_discount_pct, infant_flat_fee, conditions_summary
-- =============================================================================
INSERT INTO fare_rules (
    name, fare_class, cabin_class, airline_code,
    refundable, cancellation_fee_before_dept, cancellation_fee_after_dept, no_show_fee,
    changeable, change_fee_before_dept, change_fee_after_dept,
    cabin_baggage_kg, checked_bags, baggage_weight_kg,
    advance_purchase_days, min_stay_days, max_stay_days,
    free_seat_selection, priority_boarding, lounge_access, is_upgradeable, mileage_accrual_pct,
    child_discount_pct, infant_flat_fee, conditions_summary
) VALUES

-- ─────────────────────────────────────────────────────────────────────────────
-- AIR SÉNÉGAL (HC)
-- ─────────────────────────────────────────────────────────────────────────────
('HC Economy Light', 'Q', 'Economy', 'HC',
 FALSE, 0, 0, 131000,
 TRUE, 65500, 131000,
 7, 0, 23, 14, 0, 365,
 FALSE, FALSE, FALSE, FALSE, 25,
 33.00, 52000,
 'Tarif non remboursable. Modification autorisée contre pénalité de 65 500 XOF avant départ. 1 bagage cabine 7 kg. Aucun bagage en soute inclus. Pas de sélection de siège gratuite.'),

('HC Economy Standard', 'Y', 'Economy', 'HC',
 TRUE, 52200, 131000, 131000,
 TRUE, 32800, 65500,
 7, 1, 23, 0, 0, 365,
 FALSE, FALSE, FALSE, TRUE, 50,
 33.00, 52000,
 'Tarif remboursable avec pénalité. Modification autorisée. 1 bagage en soute 23 kg inclus. Surclassement possible contre supplément.'),

('HC Economy Flex', 'K', 'Economy', 'HC',
 TRUE, 19700, 52200, 65500,
 TRUE, 0, 32800,
 7, 1, 23, 0, 0, 365,
 TRUE, FALSE, FALSE, TRUE, 75,
 33.00, 52000,
 'Tarif flexible entièrement remboursable avant départ (pénalité réduite). Modification gratuite avant départ. Sélection siège gratuite incluse. 1 bagage en soute 23 kg.'),

('HC Business', 'J', 'Business', 'HC',
 TRUE, 0, 131000, 196500,
 TRUE, 0, 65500,
 12, 2, 32, 0, 0, 365,
 TRUE, TRUE, TRUE, FALSE, 125,
 25.00, 52000,
 'Tarif Business entièrement remboursable avant départ. Modification gratuite avant départ. 2 bagages 32 kg, accès salon, embarquement prioritaire, siège entièrement inclinable.'),

-- ─────────────────────────────────────────────────────────────────────────────
-- AIR CÔTE D''IVOIRE (HF)
-- ─────────────────────────────────────────────────────────────────────────────
('HF Economy Promo', 'Q', 'Economy', 'HF',
 FALSE, 0, 0, 118000,
 FALSE, 0, 0,
 7, 0, 23, 21, 0, 90,
 FALSE, FALSE, FALSE, FALSE, 0,
 33.00, 52000,
 'Tarif promotionnel non remboursable et non modifiable. Achat 21 jours avant départ. Durée max séjour 90 jours. Aucun bagage en soute. Idéal pour les voyageurs flexibles aux petits budgets.'),

('HF Economy Standard', 'Y', 'Economy', 'HF',
 TRUE, 39400, 118000, 118000,
 TRUE, 26200, 52400,
 7, 1, 23, 0, 0, 365,
 FALSE, FALSE, FALSE, TRUE, 50,
 33.00, 52000,
 'Tarif standard remboursable avec pénalité. Modification autorisée. 1 bagage 23 kg. Surclassement possible.'),

('HF Business Flex', 'J', 'Business', 'HF',
 TRUE, 0, 157600, 157600,
 TRUE, 0, 78800,
 12, 2, 32, 0, 0, 365,
 TRUE, TRUE, TRUE, FALSE, 150,
 25.00, 52000,
 'Business entièrement remboursable avant départ. Siège lit à plat sur long-courriers. Accès salon, embarquement prioritaire, 2 bagages 32 kg, repas gastronomique à bord.'),

-- ─────────────────────────────────────────────────────────────────────────────
-- ASKY AIRLINES (KP)
-- ─────────────────────────────────────────────────────────────────────────────
('ASKY Economy Saver', 'Q', 'Economy', 'KP',
 FALSE, 0, 0, 98500,
 TRUE, 49200, 98500,
 7, 0, 20, 7, 0, 180,
 FALSE, FALSE, FALSE, FALSE, 25,
 33.00, 52000,
 'Tarif économique non remboursable. Modification payante uniquement avant départ. 7 jours d''achat anticipé minimum. Aucun bagage en soute inclus. Idéal voyages courts en Afrique de l''Ouest.'),

('ASKY Economy Standard', 'Y', 'Economy', 'KP',
 TRUE, 32800, 98500, 98500,
 TRUE, 19700, 49200,
 7, 1, 20, 0, 0, 365,
 FALSE, FALSE, FALSE, TRUE, 50,
 33.00, 52000,
 'Tarif remboursable. 1 bagage 20 kg inclus. Modification autorisée avec pénalité réduite. Réseau régional Afrique de l''Ouest et Centrale.'),

('ASKY Business', 'J', 'Business', 'KP',
 TRUE, 0, 98500, 164000,
 TRUE, 0, 49200,
 10, 2, 23, 0, 0, 365,
 TRUE, TRUE, FALSE, FALSE, 100,
 25.00, 52000,
 'Business ASKY : siège large avec plus d''espace. 2 bagages 23 kg. Embarquement prioritaire. Repas à bord amélioré. Salon disponible sur les hubs principaux (LFW, ABJ).'),

-- ─────────────────────────────────────────────────────────────────────────────
-- KENYA AIRWAYS (KQ)
-- ─────────────────────────────────────────────────────────────────────────────
('KQ Economy Light', 'Q', 'Economy', 'KQ',
 FALSE, 0, 0, 164000,
 TRUE, 82000, 164000,
 7, 0, 23, 14, 0, 365,
 FALSE, FALSE, FALSE, FALSE, 25,
 33.00, 52000,
 'Economy Light non remboursable. Modification payante avant départ uniquement. Achat 14 jours à l''avance. Bagage cabine 7 kg uniquement. Idéal voyageurs légers sans bagages.'),

('KQ Economy Classic', 'Y', 'Economy', 'KQ',
 TRUE, 65600, 164000, 164000,
 TRUE, 32800, 82000,
 7, 1, 23, 0, 0, 365,
 FALSE, FALSE, FALSE, TRUE, 50,
 33.00, 52000,
 'Economy Classic : tarif standard avec 1 bagage 23 kg. Remboursable avec pénalité. Modification autorisée. Programme Flying Blue applicable.'),

('KQ Business Premier', 'J', 'Business', 'KQ',
 TRUE, 0, 164000, 246000,
 TRUE, 0, 82000,
 12, 2, 32, 0, 0, 365,
 TRUE, TRUE, TRUE, FALSE, 150,
 25.00, 52000,
 'Business Premier Kenya Airways : siège lit à plat, accès salon Pride Lounge, 2 bagages 32 kg, repas gastronomique. Remboursable avant départ sans pénalité. Modification gratuite.'),

-- ─────────────────────────────────────────────────────────────────────────────
-- RWANDAIR (WB)
-- ─────────────────────────────────────────────────────────────────────────────
('WB Economy Eco', 'Q', 'Economy', 'WB',
 FALSE, 0, 0, 164000,
 TRUE, 65600, 164000,
 7, 0, 23, 14, 3, 365,
 FALSE, FALSE, FALSE, FALSE, 25,
 33.00, 52000,
 'Tarif Economy Eco non remboursable. Achat 14 jours à l''avance. Modification avant départ avec pénalité. Bagage cabine 7 kg. Aucun bagage soute inclus. Connexion hub Kigali (KGL).'),

('WB Economy Saver', 'Y', 'Economy', 'WB',
 TRUE, 52400, 164000, 164000,
 TRUE, 32800, 65600,
 7, 1, 23, 0, 0, 365,
 FALSE, FALSE, FALSE, TRUE, 50,
 33.00, 52000,
 'Economy Saver remboursable. 1 bagage 23 kg. Modification payante avant départ. Réseau Afrique centrale et orientale.'),

('WB Business Class', 'J', 'Business', 'WB',
 TRUE, 0, 164000, 246000,
 TRUE, 0, 65600,
 12, 2, 32, 0, 0, 365,
 TRUE, TRUE, TRUE, FALSE, 125,
 25.00, 52000,
 'Business RwandAir : siège inclinable 160°, accès lounge Kigali et hubs partenaires, 2 bagages 32 kg, repas multi-services, wi-fi disponible à bord sur B787.'),

-- ─────────────────────────────────────────────────────────────────────────────
-- EGYPT AIR (MS)
-- ─────────────────────────────────────────────────────────────────────────────
('MS Economy Light', 'Q', 'Economy', 'MS',
 FALSE, 0, 0, 131000,
 TRUE, 65500, 131000,
 7, 0, 23, 14, 0, 365,
 FALSE, FALSE, FALSE, FALSE, 25,
 33.00, 52000,
 'Tarif non remboursable. Modification avant départ avec pénalité. 14 jours d''achat anticipé. Aucun bagage soute. Idéal vols Afrique du Nord / Moyen-Orient.'),

('MS Economy Standard', 'Y', 'Economy', 'MS',
 TRUE, 52200, 131000, 131000,
 TRUE, 26100, 65500,
 7, 1, 23, 0, 0, 365,
 FALSE, FALSE, FALSE, TRUE, 50,
 33.00, 52000,
 'Tarif standard EgyptAir. Remboursable avec pénalité. 1 bagage 23 kg. Modification autorisée. Hub Le Caire (CAI) avec connexions moyen-orient et Afrique.'),

('MS Business Class', 'J', 'Business', 'MS',
 TRUE, 0, 131000, 196500,
 TRUE, 0, 65500,
 12, 2, 32, 0, 0, 365,
 TRUE, TRUE, TRUE, FALSE, 125,
 25.00, 52000,
 'Business EgyptAir : siège lit à plat sur B787 et B777. Accès Cairo Business Lounge. 2 bagages 32 kg. Repas gastronomique et boissons premium. Accès Skyteam lounge network.'),

-- ─────────────────────────────────────────────────────────────────────────────
-- ROYAL AIR MAROC (AT)
-- ─────────────────────────────────────────────────────────────────────────────
('AT Economy Eco', 'Q', 'Economy', 'AT',
 FALSE, 0, 0, 131000,
 TRUE, 52200, 131000,
 7, 0, 23, 21, 0, 90,
 FALSE, FALSE, FALSE, FALSE, 0,
 33.00, 52000,
 'Tarif non remboursable. Non modifiable. Achat 21 jours avant départ, séjour max 90 jours. Aucun bagage soute. Vols Afrique du Nord, Afrique sub-saharienne, Europe.'),

('AT Economy Full', 'Y', 'Economy', 'AT',
 TRUE, 52200, 131000, 131000,
 TRUE, 26100, 65500,
 7, 1, 23, 0, 0, 365,
 FALSE, FALSE, FALSE, TRUE, 50,
 33.00, 52000,
 'Tarif Economy plein tarif. Remboursable avec pénalité. 1 bagage 23 kg. Modification autorisée. Programme Safar Flyer applicable. Hub Casablanca (CMN).'),

('AT Premium Economy', 'W', 'PremiumEconomy', 'AT',
 TRUE, 26100, 131000, 196500,
 TRUE, 0, 65500,
 10, 2, 23, 0, 0, 365,
 TRUE, FALSE, FALSE, TRUE, 100,
 30.00, 52000,
 'Premium Economy Royal Air Maroc : siège plus large avec plus d''espace jambes (38 pouces). Repas amélioré. 2 bagages 23 kg. Sélection siège gratuite. Modification gratuite avant départ.'),

('AT Business Full', 'J', 'Business', 'AT',
 TRUE, 0, 131000, 262000,
 TRUE, 0, 52200,
 12, 2, 32, 0, 0, 365,
 TRUE, TRUE, TRUE, FALSE, 150,
 25.00, 52000,
 'Business Royal Air Maroc : siège lie-flat sur long-courriers. Accès Club Maroc Lounge. 2 bagages 32 kg. Repas gastronomique signature. Service à bord premium. Réseau mondial via hub CMN.'),

-- ─────────────────────────────────────────────────────────────────────────────
-- ETHIOPIAN AIRLINES (ET)
-- ─────────────────────────────────────────────────────────────────────────────
('ET Economy Saver', 'Q', 'Economy', 'ET',
 FALSE, 0, 0, 108896,
 TRUE, 54448, 108896,
 7, 0, 23, 14, 0, 365,
 FALSE, FALSE, FALSE, FALSE, 25,
 33.00, 52000,
 'Economy Saver non remboursable. Modification avant départ avec pénalité de 50%. 14 jours d''achat anticipé. Aucun bagage soute. Connexions mondiales via hub Addis-Abeba (ADD).'),

('ET Economy Standard', 'Y', 'Economy', 'ET',
 TRUE, 43558, 108896, 108896,
 TRUE, 26224, 54448,
 7, 1, 23, 0, 0, 365,
 FALSE, FALSE, FALSE, TRUE, 50,
 33.00, 52000,
 'Economy Standard Ethiopian. Remboursable avec pénalité. 1 bagage 23 kg. Modification autorisée. Programme ShebaMiles applicable. Meilleure connectivité Afrique-Monde via ADD.'),

('ET Premium Economy', 'W', 'PremiumEconomy', 'ET',
 TRUE, 21779, 108896, 163344,
 TRUE, 0, 54448,
 10, 2, 23, 0, 0, 365,
 TRUE, FALSE, FALSE, TRUE, 100,
 30.00, 52000,
 'Premium Economy Ethiopian Airlines sur B787 Dreamliner. Siège large 19 pouces, inclinaison 20°. 2 bagages 23 kg. Repas amélioré. Sélection siège gratuite. Modification gratuite avant départ.'),

('ET Business Cloud Nine', 'J', 'Business', 'ET',
 TRUE, 0, 163344, 326688,
 TRUE, 0, 81672,
 12, 2, 32, 0, 0, 365,
 TRUE, TRUE, TRUE, FALSE, 200,
 25.00, 52000,
 'Business Cloud Nine Ethiopian : siège lit à plat, accès Cloud Nine Lounge à ADD, 2 bagages 32 kg, repas gastronomique, amenity kit Bulgari, wi-fi haut débit. Meilleure note SkyTrax Afrique.')

ON CONFLICT DO NOTHING;

-- 50+ African flights
INSERT INTO flights (
    flight_number, airline_code, origin, destination, departure_time, arrival_time, aircraft_id,
    eco_capacity, eco_available, eco_base_price,
    premium_eco_capacity, premium_eco_available, premium_eco_base_price,
    biz_capacity, biz_available, biz_base_price,
    first_capacity, first_available, first_base_price
) VALUES
    ('HC100', 'HC', 'ABJ', 'DKR', NOW() + INTERVAL '7 days 12 hours', NOW() + INTERVAL '7 days 24 hours', 4, 162, 155, 207296.00, 0, 0, 0.00, 12, 12, 621888.00, 0, 0, 0.00),
    ('HF101', 'HF', 'LFW', 'ABJ', NOW() + INTERVAL '28 days 20 hours', NOW() + INTERVAL '28 days 31 hours', 6, 110, 61, 218448.00, 0, 0, 0.00, 20, 11, 655344.00, 0, 0, 0.00),
    ('HC102', 'HC', 'JFK', 'DKR', NOW() + INTERVAL '2 days 6 hours', NOW() + INTERVAL '2 days 9 hours', 2, 216, 139, 108896.00, 30, 19, 163344.00, 42, 31, 326688.00, 8, 8, 653376.00),
    ('KP103', 'KP', 'LOS', 'LFW', NOW() + INTERVAL '10 days 16 hours', NOW() + INTERVAL '10 days 23 hours', 4, 162, 158, 207296.00, 0, 0, 0.00, 12, 7, 621888.00, 0, 0, 0.00),
    ('ET104', 'ET', 'ADD', 'DXB', NOW() + INTERVAL '1 days 6 hours', NOW() + INTERVAL '1 days 18 hours', 5, 238, 189, 242720.00, 30, 26, 364080.00, 22, 19, 728160.00, 0, 0, 0.00),
    ('HC105', 'HC', 'DKR', 'BKO', NOW() + INTERVAL '15 days 13 hours', NOW() + INTERVAL '15 days 18 hours', 3, 148, 81, 132512.00, 12, 12, 198768.00, 20, 16, 397536.00, 0, 0, 0.00),
    ('MS106', 'MS', 'CDG', 'CAI', NOW() + INTERVAL '24 days 9 hours', NOW() + INTERVAL '24 days 17 hours', 5, 238, 148, 215168.00, 30, 25, 322752.00, 22, 15, 645504.00, 0, 0, 0.00),
    ('KQ107', 'KQ', 'NBO', 'DXB', NOW() + INTERVAL '5 days 20 hours', NOW() + INTERVAL '5 days 25 hours', 1, 298, 186, 99056.00, 42, 26, 148584.00, 48, 40, 297168.00, 8, 7, 594336.00),
    ('HC108', 'HC', 'DKR', 'BKO', NOW() + INTERVAL '18 days 0 hours', NOW() + INTERVAL '18 days 9 hours', 3, 148, 133, 156784.00, 12, 11, 235176.00, 20, 10, 470352.00, 0, 0, 0.00),
    ('AT109', 'AT', 'CMN', 'DXB', NOW() + INTERVAL '11 days 5 hours', NOW() + INTERVAL '11 days 15 hours', 1, 298, 209, 247312.00, 42, 21, 370968.00, 48, 44, 741936.00, 8, 7, 1483872.00),
    ('KP110', 'KP', 'ACC', 'LFW', NOW() + INTERVAL '13 days 18 hours', NOW() + INTERVAL '13 days 22 hours', 4, 162, 100, 199424.00, 0, 0, 0.00, 12, 6, 598272.00, 0, 0, 0.00),
    ('HC111', 'HC', 'DKR', 'CMN', NOW() + INTERVAL '10 days 8 hours', NOW() + INTERVAL '10 days 14 hours', 3, 148, 126, 253216.00, 12, 11, 379824.00, 20, 11, 759648.00, 0, 0, 0.00),
    ('MS112', 'MS', 'CAI', 'ADD', NOW() + INTERVAL '12 days 0 hours', NOW() + INTERVAL '12 days 3 hours', 3, 148, 122, 189584.00, 12, 11, 284376.00, 20, 10, 568752.00, 0, 0, 0.00),
    ('HF113', 'HF', 'ABJ', 'ACC', NOW() + INTERVAL '3 days 4 hours', NOW() + INTERVAL '3 days 7 hours', 4, 162, 140, 156128.00, 0, 0, 0.00, 12, 12, 468384.00, 0, 0, 0.00),
    ('KP114', 'KP', 'OUA', 'LFW', NOW() + INTERVAL '13 days 10 hours', NOW() + INTERVAL '13 days 13 hours', 3, 148, 141, 150224.00, 12, 12, 225336.00, 20, 17, 450672.00, 0, 0, 0.00),
    ('MS115', 'MS', 'DXB', 'CAI', NOW() + INTERVAL '26 days 6 hours', NOW() + INTERVAL '26 days 10 hours', 2, 216, 188, 180400.00, 30, 27, 270600.00, 42, 35, 541200.00, 8, 4, 1082400.00),
    ('HF116', 'HF', 'ABJ', 'LOS', NOW() + INTERVAL '18 days 12 hours', NOW() + INTERVAL '18 days 21 hours', 7, 84, 77, 228944.00, 0, 0, 0.00, 16, 13, 686832.00, 0, 0, 0.00),
    ('MS117', 'MS', 'DXB', 'CAI', NOW() + INTERVAL '3 days 8 hours', NOW() + INTERVAL '3 days 22 hours', 5, 238, 127, 202704.00, 30, 26, 304056.00, 22, 20, 608112.00, 0, 0, 0.00),
    ('KP118', 'KP', 'ABJ', 'LFW', NOW() + INTERVAL '7 days 6 hours', NOW() + INTERVAL '7 days 20 hours', 4, 162, 88, 226976.00, 0, 0, 0.00, 12, 12, 680928.00, 0, 0, 0.00),
    ('KQ119', 'KQ', 'NBO', 'DAR', NOW() + INTERVAL '26 days 19 hours', NOW() + INTERVAL '26 days 30 hours', 6, 110, 77, 185648.00, 0, 0, 0.00, 20, 12, 556944.00, 0, 0, 0.00),
    ('WB120', 'WB', 'DXB', 'KGL', NOW() + INTERVAL '4 days 4 hours', NOW() + INTERVAL '4 days 13 hours', 5, 238, 192, 242720.00, 30, 29, 364080.00, 22, 16, 728160.00, 0, 0, 0.00),
    ('WB121', 'WB', 'NBO', 'KGL', NOW() + INTERVAL '3 days 17 hours', NOW() + INTERVAL '3 days 21 hours', 7, 84, 73, 261088.00, 0, 0, 0.00, 16, 14, 783264.00, 0, 0, 0.00),
    ('WB122', 'WB', 'DAR', 'KGL', NOW() + INTERVAL '4 days 7 hours', NOW() + INTERVAL '4 days 18 hours', 7, 84, 68, 102336.00, 0, 0, 0.00, 16, 15, 307008.00, 0, 0, 0.00),
    ('AT123', 'AT', 'CMN', 'DXB', NOW() + INTERVAL '17 days 10 hours', NOW() + INTERVAL '17 days 22 hours', 1, 298, 253, 251904.00, 42, 23, 377856.00, 48, 29, 755712.00, 8, 7, 1511424.00),
    ('KP124', 'KP', 'DKR', 'LFW', NOW() + INTERVAL '23 days 19 hours', NOW() + INTERVAL '23 days 31 hours', 4, 162, 143, 155472.00, 0, 0, 0.00, 12, 11, 466416.00, 0, 0, 0.00),
    ('KQ125', 'KQ', 'NBO', 'JNB', NOW() + INTERVAL '6 days 13 hours', NOW() + INTERVAL '6 days 24 hours', 3, 148, 78, 139728.00, 12, 9, 209592.00, 20, 12, 419184.00, 0, 0, 0.00),
    ('HC126', 'HC', 'BKO', 'DKR', NOW() + INTERVAL '23 days 23 hours', NOW() + INTERVAL '23 days 37 hours', 7, 84, 55, 203360.00, 0, 0, 0.00, 16, 13, 610080.00, 0, 0, 0.00),
    ('MS127', 'MS', 'CMN', 'CAI', NOW() + INTERVAL '28 days 2 hours', NOW() + INTERVAL '28 days 16 hours', 3, 148, 141, 139072.00, 12, 10, 208608.00, 20, 20, 417216.00, 0, 0, 0.00),
    ('AT128', 'AT', 'CMN', 'TUN', NOW() + INTERVAL '16 days 16 hours', NOW() + INTERVAL '16 days 24 hours', 4, 162, 146, 234848.00, 0, 0, 0.00, 12, 12, 704544.00, 0, 0, 0.00),
    ('MS129', 'MS', 'CAI', 'JFK', NOW() + INTERVAL '16 days 21 hours', NOW() + INTERVAL '16 days 25 hours', 5, 238, 131, 200736.00, 30, 25, 301104.00, 22, 15, 602208.00, 0, 0, 0.00),
    ('HC130', 'HC', 'DKR', 'JFK', NOW() + INTERVAL '22 days 13 hours', NOW() + INTERVAL '22 days 21 hours', 1, 298, 180, 156128.00, 42, 30, 234192.00, 48, 31, 468384.00, 8, 4, 936768.00),
    ('HC131', 'HC', 'DKR', 'ABJ', NOW() + INTERVAL '20 days 14 hours', NOW() + INTERVAL '20 days 23 hours', 6, 110, 81, 236816.00, 0, 0, 0.00, 20, 14, 710448.00, 0, 0, 0.00),
    ('HC132', 'HC', 'DKR', 'CMN', NOW() + INTERVAL '4 days 12 hours', NOW() + INTERVAL '4 days 26 hours', 3, 148, 77, 159408.00, 12, 12, 239112.00, 20, 13, 478224.00, 0, 0, 0.00),
    ('KP133', 'KP', 'LFW', 'ABJ', NOW() + INTERVAL '27 days 17 hours', NOW() + INTERVAL '27 days 22 hours', 4, 162, 146, 146944.00, 0, 0, 0.00, 12, 6, 440832.00, 0, 0, 0.00),
    ('HC134', 'HC', 'ABJ', 'DKR', NOW() + INTERVAL '27 days 18 hours', NOW() + INTERVAL '27 days 20 hours', 7, 84, 78, 154816.00, 0, 0, 0.00, 16, 9, 464448.00, 0, 0, 0.00),
    ('ET135', 'ET', 'ADD', 'JFK', NOW() + INTERVAL '13 days 15 hours', NOW() + INTERVAL '13 days 29 hours', 5, 238, 233, 108896.00, 30, 22, 163344.00, 22, 17, 326688.00, 0, 0, 0.00),
    ('KP136', 'KP', 'ABJ', 'LFW', NOW() + INTERVAL '26 days 15 hours', NOW() + INTERVAL '26 days 24 hours', 7, 84, 47, 127920.00, 0, 0, 0.00, 16, 11, 383760.00, 0, 0, 0.00),
    ('HF137', 'HF', 'ABJ', 'CDG', NOW() + INTERVAL '20 days 18 hours', NOW() + INTERVAL '20 days 30 hours', 1, 298, 158, 169904.00, 42, 33, 254856.00, 48, 28, 509712.00, 8, 8, 1019424.00),
    ('WB138', 'WB', 'KGL', 'LHR', NOW() + INTERVAL '22 days 5 hours', NOW() + INTERVAL '22 days 18 hours', 2, 216, 186, 177120.00, 30, 26, 265680.00, 42, 31, 531360.00, 8, 8, 1062720.00),
    ('HF139', 'HF', 'ABJ', 'LFW', NOW() + INTERVAL '11 days 10 hours', NOW() + INTERVAL '11 days 17 hours', 6, 110, 66, 238784.00, 0, 0, 0.00, 20, 12, 716352.00, 0, 0, 0.00),
    ('KQ140', 'KQ', 'LHR', 'NBO', NOW() + INTERVAL '28 days 15 hours', NOW() + INTERVAL '28 days 19 hours', 2, 216, 173, 152192.00, 30, 20, 228288.00, 42, 34, 456576.00, 8, 7, 913152.00),
    ('KQ141', 'KQ', 'ADD', 'NBO', NOW() + INTERVAL '25 days 18 hours', NOW() + INTERVAL '25 days 31 hours', 6, 110, 98, 146288.00, 0, 0, 0.00, 20, 13, 438864.00, 0, 0, 0.00),
    ('WB142', 'WB', 'NBO', 'KGL', NOW() + INTERVAL '9 days 21 hours', NOW() + INTERVAL '9 days 27 hours', 3, 148, 106, 228288.00, 12, 9, 342432.00, 20, 18, 684864.00, 0, 0, 0.00),
    ('KQ143', 'KQ', 'NBO', 'LHR', NOW() + INTERVAL '3 days 23 hours', NOW() + INTERVAL '3 days 28 hours', 5, 238, 161, 150880.00, 30, 23, 226320.00, 22, 12, 452640.00, 0, 0, 0.00),
    ('AT144', 'AT', 'CMN', 'DKR', NOW() + INTERVAL '29 days 21 hours', NOW() + INTERVAL '29 days 30 hours', 4, 162, 142, 141040.00, 0, 0, 0.00, 12, 6, 423120.00, 0, 0, 0.00),
    ('KQ145', 'KQ', 'NBO', 'DXB', NOW() + INTERVAL '23 days 14 hours', NOW() + INTERVAL '23 days 24 hours', 5, 238, 177, 112176.00, 30, 23, 168264.00, 22, 20, 336528.00, 0, 0, 0.00),
    ('HF146', 'HF', 'CDG', 'ABJ', NOW() + INTERVAL '4 days 14 hours', NOW() + INTERVAL '4 days 27 hours', 2, 216, 171, 258464.00, 30, 25, 387696.00, 42, 28, 775392.00, 8, 6, 1550784.00),
    ('ET147', 'ET', 'KGL', 'ADD', NOW() + INTERVAL '4 days 1 hours', NOW() + INTERVAL '4 days 5 hours', 6, 110, 88, 188272.00, 0, 0, 0.00, 20, 20, 564816.00, 0, 0, 0.00),
    ('ET148', 'ET', 'ADD', 'LHR', NOW() + INTERVAL '26 days 0 hours', NOW() + INTERVAL '26 days 3 hours', 1, 298, 257, 154816.00, 42, 25, 232224.00, 48, 30, 464448.00, 8, 6, 928896.00),
    ('KQ149', 'KQ', 'DAR', 'NBO', NOW() + INTERVAL '2 days 4 hours', NOW() + INTERVAL '2 days 10 hours', 3, 148, 145, 261088.00, 12, 9, 391632.00, 20, 20, 783264.00, 0, 0, 0.00),
    ('WB150', 'WB', 'JNB', 'KGL', NOW() + INTERVAL '9 days 4 hours', NOW() + INTERVAL '9 days 7 hours', 7, 84, 80, 238128.00, 0, 0, 0.00, 16, 11, 714384.00, 0, 0, 0.00),
    ('WB151', 'WB', 'KGL', 'LHR', NOW() + INTERVAL '8 days 13 hours', NOW() + INTERVAL '8 days 21 hours', 2, 216, 110, 209920.00, 30, 22, 314880.00, 42, 21, 629760.00, 8, 6, 1259520.00),
    ('MS152', 'MS', 'LHR', 'CAI', NOW() + INTERVAL '10 days 4 hours', NOW() + INTERVAL '10 days 16 hours', 1, 298, 231, 156784.00, 42, 27, 235176.00, 48, 26, 470352.00, 8, 5, 940704.00),
    ('KQ153', 'KQ', 'DXB', 'NBO', NOW() + INTERVAL '18 days 10 hours', NOW() + INTERVAL '18 days 15 hours', 2, 216, 125, 181712.00, 30, 24, 272568.00, 42, 35, 545136.00, 8, 8, 1090272.00),
    ('HC154', 'HC', 'ABJ', 'DKR', NOW() + INTERVAL '8 days 18 hours', NOW() + INTERVAL '8 days 28 hours', 6, 110, 59, 189584.00, 0, 0, 0.00, 20, 15, 568752.00, 0, 0, 0.00)
ON CONFLICT DO NOTHING;


-- Les sièges sont maintenant générés automatiquement via le trigger trg_flights_auto_seats

-- Admin user (password: admin123 - CHANGE IN PRODUCTION)
INSERT INTO users (email, username, hashed_password, is_admin, full_name) VALUES
    ('admin@pss.local', 'admin',
     crypt('admin123', gen_salt('bf')),
     TRUE, 'PSS Administrator')
ON CONFLICT DO NOTHING;
