"""SQLite storage layer.

The database is a working index; the committed JSON export in `data/export/`
is the durable, diffable, git-tracked source of truth. `export` / `import`
round-trip losslessly.

Design rule (requirement 11/12): rows are never destructively rewritten when a
model changes. Mutable facts live in `model_history`; measurements live in
append-only tables.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Iterable

from . import config

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS sources (
    id                  TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    url                 TEXT NOT NULL,
    category            TEXT NOT NULL,
    provides            TEXT,
    access_method       TEXT,
    requires_credentials INTEGER DEFAULT 0,
    free                INTEGER DEFAULT 1,
    update_frequency    TEXT,
    adapter             TEXT,
    limitations         TEXT,
    status              TEXT DEFAULT 'unknown',
    last_attempt        TEXT,
    last_success        TEXT,
    items_seen          INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS models (
    id                  TEXT PRIMARY KEY,          -- canonical internal id
    advertised_name     TEXT,
    stealth_codename    TEXT,
    original_model_id   TEXT,
    suspected_developer TEXT,
    confirmed_developer TEXT,
    model_family        TEXT,
    first_seen          TEXT,
    last_seen           TEXT,
    status              TEXT DEFAULT 'NEW',
    identity_confidence TEXT DEFAULT 'UNKNOWN',
    identity_score      REAL DEFAULT 0.0,
    benchmark_status    TEXT DEFAULT 'UNTESTED',
    open_weights        INTEGER,
    canonical_slug      TEXT,
    notes               TEXT,
    created_at          TEXT,
    updated_at          TEXT
);

CREATE TABLE IF NOT EXISTS aliases (
    model_id    TEXT NOT NULL REFERENCES models(id) ON DELETE CASCADE,
    alias       TEXT NOT NULL,
    alias_key   TEXT NOT NULL,
    source_id   TEXT,
    first_seen  TEXT,
    PRIMARY KEY (model_id, alias)
);
CREATE INDEX IF NOT EXISTS idx_alias_key ON aliases(alias_key);

CREATE TABLE IF NOT EXISTS deployments (
    id                  TEXT PRIMARY KEY,
    model_id            TEXT NOT NULL REFERENCES models(id) ON DELETE CASCADE,
    provider            TEXT NOT NULL,
    provider_model_id   TEXT NOT NULL,
    endpoint            TEXT,
    availability        TEXT DEFAULT 'unknown',
    free                INTEGER DEFAULT 0,
    requires_card       INTEGER,
    daily_quota         INTEGER,
    rpm_limit           INTEGER,
    tpm_limit           INTEGER,
    context_limit       INTEGER,
    output_limit        INTEGER,
    supports_tools      INTEGER,
    supports_streaming  INTEGER,
    exposes_usage       INTEGER,
    privacy             TEXT,
    price_in_per_mtok   REAL,
    price_out_per_mtok  REAL,
    free_evidence       TEXT,
    source_id           TEXT,
    first_seen          TEXT,
    last_seen           TEXT,
    last_verified       TEXT,
    raw_json            TEXT,
    UNIQUE (provider, provider_model_id)
);
CREATE INDEX IF NOT EXISTS idx_dep_model ON deployments(model_id);

CREATE TABLE IF NOT EXISTS evidence (
    id          TEXT PRIMARY KEY,
    model_id    TEXT NOT NULL,
    kind        TEXT NOT NULL,
    claim       TEXT NOT NULL,
    detail      TEXT,
    source_id   TEXT,
    url         TEXT,
    weight      REAL DEFAULT 0.0,
    confidence  TEXT,
    observed_at TEXT,
    status      TEXT DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_evidence_model ON evidence(model_id);

CREATE TABLE IF NOT EXISTS model_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    model_id    TEXT NOT NULL,
    field       TEXT NOT NULL,
    old_value   TEXT,
    new_value   TEXT,
    changed_at  TEXT NOT NULL,
    source_id   TEXT
);
CREATE INDEX IF NOT EXISTS idx_hist_model ON model_history(model_id);

CREATE TABLE IF NOT EXISTS scan_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id   TEXT NOT NULL,
    started_at  TEXT,
    finished_at TEXT,
    status      TEXT,
    items_found INTEGER DEFAULT 0,
    items_new   INTEGER DEFAULT 0,
    items_changed INTEGER DEFAULT 0,
    items_removed INTEGER DEFAULT 0,
    note        TEXT
);

CREATE TABLE IF NOT EXISTS queue (
    model_id    TEXT PRIMARY KEY REFERENCES models(id) ON DELETE CASCADE,
    status      TEXT NOT NULL DEFAULT 'NEW',
    priority    REAL DEFAULT 0.0,
    reasons     TEXT,
    attempts    INTEGER DEFAULT 0,
    updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS quota_ledger (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    provider    TEXT NOT NULL,
    model       TEXT,
    ts          TEXT NOT NULL,
    day         TEXT NOT NULL,
    requests    INTEGER DEFAULT 0,
    tokens_in   INTEGER DEFAULT 0,
    tokens_out  INTEGER DEFAULT 0,
    latency_ms  REAL,
    ttft_ms     REAL,
    status      TEXT,
    note        TEXT
);
CREATE INDEX IF NOT EXISTS idx_ledger_day ON quota_ledger(day, provider);

CREATE TABLE IF NOT EXISTS bench_suites (
    id          TEXT PRIMARY KEY,
    level       INTEGER NOT NULL,
    version     TEXT NOT NULL,
    description TEXT,
    n_prompts   INTEGER,
    sha         TEXT,
    created_at  TEXT
);

CREATE TABLE IF NOT EXISTS bench_runs (
    id              TEXT PRIMARY KEY,
    started_at      TEXT,
    finished_at     TEXT,
    suite_id        TEXT,
    model_id        TEXT,
    deployment_id   TEXT,
    authorized_by   TEXT,
    plan_sha        TEXT,
    budget_requests INTEGER,
    budget_tokens   INTEGER,
    requests_used   INTEGER DEFAULT 0,
    tokens_used     INTEGER DEFAULT 0,
    status          TEXT,
    note            TEXT
);

CREATE TABLE IF NOT EXISTS bench_results (
    id              TEXT PRIMARY KEY,
    run_id          TEXT,
    model_id        TEXT NOT NULL,
    deployment_id   TEXT,
    provider        TEXT,
    suite_id        TEXT,
    suite_version   TEXT,
    level           INTEGER,
    prompt_id       TEXT NOT NULL,
    dimension       TEXT NOT NULL,
    score           REAL,
    max_score       REAL,
    grader          TEXT,
    passed          INTEGER,
    output_sha      TEXT,
    output_excerpt  TEXT,
    latency_ms      REAL,
    ttft_ms         REAL,
    tokens_in       INTEGER,
    tokens_out      INTEGER,
    executed_at     TEXT,
    raw_meta        TEXT
);
CREATE INDEX IF NOT EXISTS idx_res_model ON bench_results(model_id, suite_version);

CREATE TABLE IF NOT EXISTS fingerprints (
    id              TEXT PRIMARY KEY,
    model_id        TEXT NOT NULL,
    deployment_id   TEXT,
    traits          TEXT,
    matched_model_id TEXT,
    similarity      REAL,
    confidence      TEXT,
    created_at      TEXT
);

CREATE TABLE IF NOT EXISTS frontier (
    id          TEXT PRIMARY KEY,
    model_label TEXT NOT NULL,
    developer   TEXT,
    benchmark   TEXT NOT NULL,
    metric      TEXT,
    value       REAL,
    unit        TEXT,
    kind        TEXT NOT NULL,           -- published|independent|estimated|unverified
    as_of       TEXT,
    url         TEXT,
    verified    INTEGER DEFAULT 0,
    note        TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

TABLES_EXPORTED = (
    "sources", "models", "aliases", "deployments", "evidence", "model_history",
    "queue", "quota_ledger", "bench_suites", "bench_runs", "bench_results",
    "fingerprints", "frontier", "settings",
)


def connect(path=None) -> sqlite3.Connection:
    p = path or config.DB_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def rows(conn: sqlite3.Connection, sql: str, params: Iterable[Any] = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]


def one(conn: sqlite3.Connection, sql: str, params: Iterable[Any] = ()) -> dict | None:
    r = conn.execute(sql, tuple(params)).fetchone()
    return dict(r) if r else None


def scalar(conn: sqlite3.Connection, sql: str, params: Iterable[Any] = (), default: Any = 0) -> Any:
    r = conn.execute(sql, tuple(params)).fetchone()
    return default if r is None or r[0] is None else r[0]


def get_setting(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    r = one(conn, "SELECT value FROM settings WHERE key=?", (key,))
    if not r:
        return default
    import json
    try:
        return json.loads(r["value"])
    except ValueError:
        return r["value"]


def set_setting(conn: sqlite3.Connection, key: str, value: Any) -> None:
    import json
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, json.dumps(value)))
    conn.commit()


def reset(conn: sqlite3.Connection) -> None:
    """Drop all data (used by tests and by `import`)."""
    for t in TABLES_EXPORTED:
        conn.execute(f"DELETE FROM {t}")
    conn.commit()
