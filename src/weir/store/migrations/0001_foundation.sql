-- 0001_foundation (R4): the release 1 schema of TD-001.
CREATE SCHEMA IF NOT EXISTS weir;

CREATE TABLE weir.schema_migration (
    version     integer PRIMARY KEY,
    name        text NOT NULL,
    checksum    text NOT NULL,
    applied_at  timestamptz NOT NULL DEFAULT now()
);

-- A source is one connector reading one billing scope (FR-10).
CREATE TABLE weir.source (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    connector   text NOT NULL,
    scope       text NOT NULL DEFAULT 'default',
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (connector, scope)
);

-- One provider's charges come from one connector; its scopes may each hold them.
CREATE TABLE weir.provider_owner (
    provider_name text PRIMARY KEY,
    connector     text NOT NULL
);

CREATE TABLE weir.ingest_run (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    weir_version  text NOT NULL,
    window_start  date NOT NULL,
    window_end    date NOT NULL CHECK (window_end > window_start),
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz
);

-- FR-12: per source, the period fetched, rows read, outcome and notes.
CREATE TABLE weir.ingest_read (
    run_id     bigint NOT NULL REFERENCES weir.ingest_run,
    source_id  bigint NOT NULL REFERENCES weir.source,
    location   text NOT NULL,
    outcome    text NOT NULL CHECK (outcome IN ('ingested', 'refused')),
    rows_read  integer NOT NULL CHECK (rows_read >= 0),
    error      text,
    notes      text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (run_id, source_id),
    CHECK ((outcome = 'refused') = (error IS NOT NULL))
);

-- FR-7: an immutable snapshot of one source's lines for one charge day.
CREATE TABLE weir.revision (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id     bigint NOT NULL REFERENCES weir.source,
    charge_day    date NOT NULL,
    revision_no   integer NOT NULL CHECK (revision_no >= 1),
    content_hash  text NOT NULL,
    hash_version  smallint NOT NULL,
    line_count    integer NOT NULL CHECK (line_count > 0),
    run_id        bigint NOT NULL REFERENCES weir.ingest_run,
    UNIQUE (source_id, charge_day, revision_no)
);

-- FR-12 per day: what a run did to each day of its window.
CREATE TABLE weir.ingest_day (
    run_id       bigint NOT NULL,
    source_id    bigint NOT NULL,
    charge_day   date NOT NULL,
    outcome      text NOT NULL CHECK (outcome IN ('first', 'unchanged', 'revised', 'empty')),
    rows_read    integer NOT NULL CHECK (rows_read >= 0),
    revision_id  bigint REFERENCES weir.revision,
    PRIMARY KEY (run_id, source_id, charge_day),
    FOREIGN KEY (run_id, source_id) REFERENCES weir.ingest_read
);

CREATE TABLE weir.cost_line (
    revision_id          bigint NOT NULL REFERENCES weir.revision,
    line_no              integer NOT NULL,
    line_hash            text NOT NULL,
    provider_name        text NOT NULL,
    service_name         text NOT NULL,
    charge_period_start  timestamptz NOT NULL,
    charge_period_end    timestamptz NOT NULL,
    billed_cost          numeric NOT NULL,
    effective_cost       numeric NOT NULL,
    billing_currency     text NOT NULL CHECK (billing_currency ~ '^[A-Z]{3}$'),
    sub_account_id       text,
    resource_id          text,
    tags                 jsonb NOT NULL DEFAULT '{}',
    basis                text NOT NULL
        CHECK (basis IN ('billed', 'amortized', 'list', 'api_equivalent')),
    PRIMARY KEY (revision_id, line_no),
    CHECK (charge_period_end > charge_period_start)
);

CREATE VIEW weir.current_revision AS
    SELECT DISTINCT ON (source_id, charge_day) *
    FROM weir.revision
    ORDER BY source_id, charge_day, revision_no DESC;
