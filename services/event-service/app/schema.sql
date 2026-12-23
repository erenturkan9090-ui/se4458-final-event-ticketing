-- event-service owns this database. No other service reads it directly.

CREATE TABLE IF NOT EXISTS events (
    id            UUID PRIMARY KEY,
    organizer_id  TEXT NOT NULL,              -- Cognito "sub" of the owner
    name          TEXT NOT NULL,
    description   TEXT NOT NULL DEFAULT '',
    category      TEXT NOT NULL,
    city          TEXT NOT NULL,
    venue         TEXT NOT NULL,
    poster_key    TEXT,                       -- S3 object key
    rating_avg    NUMERIC(3,2) NOT NULL DEFAULT 0,
    rating_count  INT NOT NULL DEFAULT 0,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_events_organizer ON events (organizer_id);

CREATE TABLE IF NOT EXISTS occurrences (
    id           UUID PRIMARY KEY,
    event_id     UUID NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    starts_at    TIMESTAMPTZ NOT NULL,
    sales_start  TIMESTAMPTZ NOT NULL,
    sales_end    TIMESTAMPTZ NOT NULL,
    CHECK (sales_start < sales_end AND sales_end <= starts_at)
);
CREATE INDEX IF NOT EXISTS idx_occurrences_event ON occurrences (event_id, starts_at);

CREATE TABLE IF NOT EXISTS ticket_categories (
    id             UUID PRIMARY KEY,
    occurrence_id  UUID NOT NULL REFERENCES occurrences(id) ON DELETE CASCADE,
    name           TEXT NOT NULL,
    price          NUMERIC(10,2) NOT NULL CHECK (price > 0),
    capacity       INT NOT NULL CHECK (capacity > 0),
    available      INT NOT NULL,
    CHECK (available >= 0 AND available <= capacity),
    UNIQUE (occurrence_id, name)
);
CREATE INDEX IF NOT EXISTS idx_categories_occurrence ON ticket_categories (occurrence_id);

-- one row per booking reference, so a repeated reserve/release call
-- does not change the stock twice
CREATE TABLE IF NOT EXISTS reservations (
    booking_ref         TEXT PRIMARY KEY,
    ticket_category_id  UUID NOT NULL REFERENCES ticket_categories(id),
    quantity            INT NOT NULL CHECK (quantity > 0),
    unit_price          NUMERIC(10,2) NOT NULL,
    status              TEXT NOT NULL CHECK (status IN ('RESERVED', 'RELEASED')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    released_at         TIMESTAMPTZ
);

-- message ids already handled by the worker (duplicate delivery protection)
CREATE TABLE IF NOT EXISTS processed_messages (
    message_id    TEXT PRIMARY KEY,
    processed_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
