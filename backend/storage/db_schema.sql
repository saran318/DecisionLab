-- Phase 4B/4C: PostgreSQL schema for private user-specific DecisionLab records
-- Compatible with AWS Amplify Basic PostgreSQL (1 GB / backend free tier).
-- Reversible:
--   DROP TABLE IF EXISTS usage_events, global_monthly_usage, global_daily_usage,
--                        user_daily_usage, chat_sessions, decisions;

CREATE TABLE IF NOT EXISTS decisions (
    owner_id        TEXT        NOT NULL,
    decision_id     TEXT        NOT NULL,
    title           TEXT        NOT NULL DEFAULT 'Untitled decision',
    description     TEXT        NOT NULL DEFAULT '',
    status          TEXT        NOT NULL DEFAULT 'completed',
    decision_json   JSONB       NOT NULL,
    result_json     JSONB,
    revision        TEXT        NOT NULL,
    schema_version  INTEGER     NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (owner_id, decision_id)
);

CREATE INDEX IF NOT EXISTS idx_decisions_owner_updated
    ON decisions (owner_id, updated_at DESC);

-- Optional defense-in-depth Row-Level Security (RLS) policy:
-- Set `app.current_owner_id` per transaction via `SELECT set_config('app.current_owner_id', $1, true)`.
ALTER TABLE decisions ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS decisions_owner_isolation ON decisions;
CREATE POLICY decisions_owner_isolation ON decisions
    USING (owner_id = current_setting('app.current_owner_id', true))
    WITH CHECK (owner_id = current_setting('app.current_owner_id', true));

-- Phase 4C: Account-scoped persistent chat sessions (never stores API keys or active approvals)
CREATE TABLE IF NOT EXISTS chat_sessions (
    owner_id            TEXT        NOT NULL,
    session_id          TEXT        NOT NULL,
    decision_id         TEXT,
    decision_revision   TEXT,
    messages_json       JSONB       NOT NULL DEFAULT '[]'::jsonb,
    decision_json       JSONB       NOT NULL DEFAULT '{}'::jsonb,
    schema_version      INTEGER     NOT NULL DEFAULT 1,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_activity_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (owner_id, session_id)
);

CREATE INDEX IF NOT EXISTS idx_chat_sessions_owner_activity
    ON chat_sessions (owner_id, last_activity_at DESC);

ALTER TABLE chat_sessions ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS chat_sessions_owner_isolation ON chat_sessions;
CREATE POLICY chat_sessions_owner_isolation ON chat_sessions
    USING (owner_id = current_setting('app.current_owner_id', true))
    WITH CHECK (owner_id = current_setting('app.current_owner_id', true));

-- Phase 4C: Account-scoped AI usage quotas (30 messages/account/UTC day) & global cost ledger
CREATE TABLE IF NOT EXISTS user_daily_usage (
    owner_id        TEXT        NOT NULL,
    utc_day         TEXT        NOT NULL,
    messages_used   INTEGER     NOT NULL DEFAULT 0,
    provider_calls  INTEGER     NOT NULL DEFAULT 0,
    PRIMARY KEY (owner_id, utc_day)
);

ALTER TABLE user_daily_usage ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS user_daily_usage_owner_isolation ON user_daily_usage;
CREATE POLICY user_daily_usage_owner_isolation ON user_daily_usage
    USING (owner_id = current_setting('app.current_owner_id', true))
    WITH CHECK (owner_id = current_setting('app.current_owner_id', true));

CREATE TABLE IF NOT EXISTS global_daily_usage (
    utc_day         TEXT        PRIMARY KEY,
    provider_calls  INTEGER     NOT NULL DEFAULT 0,
    succeeded       INTEGER     NOT NULL DEFAULT 0,
    failed          INTEGER     NOT NULL DEFAULT 0,
    retries         INTEGER     NOT NULL DEFAULT 0,
    input_tokens    INTEGER     NOT NULL DEFAULT 0,
    output_tokens   INTEGER     NOT NULL DEFAULT 0,
    total_tokens    INTEGER     NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS global_monthly_usage (
    utc_month       TEXT        PRIMARY KEY,
    provider_calls  INTEGER     NOT NULL DEFAULT 0,
    succeeded       INTEGER     NOT NULL DEFAULT 0,
    failed          INTEGER     NOT NULL DEFAULT 0,
    retries         INTEGER     NOT NULL DEFAULT 0,
    input_tokens    INTEGER     NOT NULL DEFAULT 0,
    output_tokens   INTEGER     NOT NULL DEFAULT 0,
    total_tokens    INTEGER     NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS usage_events (
    id              BIGSERIAL   PRIMARY KEY,
    ts_utc          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    owner_id        TEXT        NOT NULL,
    provider        TEXT,
    model           TEXT,
    outcome         TEXT        NOT NULL,
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    total_tokens    INTEGER,
    reason          TEXT
);

CREATE INDEX IF NOT EXISTS idx_usage_events_owner_ts
    ON usage_events (owner_id, ts_utc DESC);
