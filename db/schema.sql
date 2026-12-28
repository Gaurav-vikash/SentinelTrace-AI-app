-- SentinelTrace AI - investigation datastore (SQLite for local demo;
-- all queries are parameterized and read-only at the tool layer).

CREATE TABLE IF NOT EXISTS users (
    user_id        TEXT PRIMARY KEY,
    full_name      TEXT NOT NULL,
    country        TEXT NOT NULL,
    kyc_status     TEXT NOT NULL,            -- VERIFIED | PENDING | FAILED
    account_age_days INTEGER NOT NULL,
    risk_flags     TEXT NOT NULL DEFAULT '[]',-- JSON array
    usual_city     TEXT,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS merchants (
    merchant_id    TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    category       TEXT NOT NULL,            -- cafe | travel | crypto | retail | utility
    country        TEXT NOT NULL,
    mcc            TEXT,
    risk_tier      TEXT NOT NULL DEFAULT 'LOW',  -- LOW | MEDIUM | HIGH | SANCTIONED
    sanctions_flag INTEGER NOT NULL DEFAULT 0,
    avg_ticket     REAL,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    tx_id          TEXT PRIMARY KEY,
    user_id        TEXT NOT NULL,
    merchant_id    TEXT NOT NULL,
    amount         REAL NOT NULL,
    currency       TEXT NOT NULL DEFAULT 'INR',
    ts             TEXT NOT NULL,            -- ISO8601 UTC
    ip_address     TEXT NOT NULL,
    device_id      TEXT NOT NULL,
    merchant_country TEXT,
    channel        TEXT NOT NULL DEFAULT 'web',
    status         TEXT NOT NULL DEFAULT 'FLAGGED'
);

CREATE TABLE IF NOT EXISTS ip_logs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        TEXT NOT NULL,
    ip_address     TEXT NOT NULL,
    lat            REAL NOT NULL,
    lon            REAL NOT NULL,
    ts             TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    user_id        TEXT NOT NULL,
    device_id      TEXT NOT NULL,
    first_seen     TEXT NOT NULL,
    last_seen      TEXT NOT NULL,
    trust          TEXT NOT NULL DEFAULT 'KNOWN',  -- KNOWN | NEW | SHARED
    PRIMARY KEY (user_id, device_id)
);

CREATE TABLE IF NOT EXISTS investigation_audits (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    tx_id          TEXT NOT NULL,
    step           TEXT NOT NULL,            -- node/tool name
    tool           TEXT,
    status         TEXT NOT NULL,            -- OK | MISSING | ERROR | SKIPPED | WARN
    detail         TEXT NOT NULL DEFAULT '{}',-- JSON
    latency_ms     REAL NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tx_user_ts ON transactions(user_id, ts);
CREATE INDEX IF NOT EXISTS idx_iplog_user_ts ON ip_logs(user_id, ts);
CREATE INDEX IF NOT EXISTS idx_audit_tx ON investigation_audits(tx_id);
