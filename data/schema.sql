-- UC Journal Assistant: SQLite schema.
-- Run by data/db.py (init_db). Drops and recreates everything, so running it twice gives the same database.
-- Rules:
--   * All money is whole pence (INTEGER), never floats.
--   * Dates are ISO text: 'YYYY-MM-DD'; timestamps are ISO text: 'YYYY-MM-DDTHH:MM:SS'.
--   * Health is stored as statuses and dates only: never conditions, diagnoses or medical evidence.
--   * Foreign keys are switched on by the connection (PRAGMA foreign_keys = ON in data/db.py).

DROP TABLE IF EXISTS audit_log;
DROP TABLE IF EXISTS agent_runs;
DROP TABLE IF EXISTS case_tokens;
DROP TABLE IF EXISTS proposed_changes;
DROP TABLE IF EXISTS drafts;
DROP TABLE IF EXISTS issues;
DROP TABLE IF EXISTS journal_messages;
DROP TABLE IF EXISTS statements;
DROP TABLE IF EXISTS claimants;

-- Synthetic claimants. "household" from PLAN.md is split into the fields the calculator needs.
CREATE TABLE claimants (
    id                    INTEGER PRIMARY KEY,
    name                  TEXT NOT NULL,                              -- synthetic only
    date_of_birth         TEXT NOT NULL,                              -- under/over 25 standard allowance
    partner_date_of_birth TEXT,                                       -- NULL = single
    children              INTEGER NOT NULL DEFAULT 0 CHECK (children >= 0),
    housing_costs         INTEGER NOT NULL DEFAULT 0 CHECK (housing_costs >= 0),  -- pence per month, 0 = none
    earnings              INTEGER NOT NULL DEFAULT 0 CHECK (earnings >= 0),       -- pence, latest assessment period
    work_capability       TEXT NOT NULL DEFAULT 'none'
        CHECK (work_capability IN ('none', 'assessment_pending', 'lcw', 'lcwra')),
    lcwra_rate            TEXT CHECK (lcwra_rate IN ('higher', 'lower')),
    health_declared_on    TEXT,                                       -- date a health condition was first reported
    flags                 TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(flags)),  -- JSON list, e.g. ["vulnerable"]
    -- lcwra_rate is set exactly when work_capability is 'lcwra'
    CHECK ((work_capability = 'lcwra') = (lcwra_rate IS NOT NULL)),
    -- any health status other than 'none' needs the date it was declared
    CHECK (work_capability = 'none' OR health_declared_on IS NOT NULL)
);

-- One monthly assessment period per row. Amounts come from the calculator.
CREATE TABLE statements (
    id                     INTEGER PRIMARY KEY,
    claimant_id            INTEGER NOT NULL REFERENCES claimants(id),
    period_start           TEXT NOT NULL,
    period_end             TEXT NOT NULL,
    standard_allowance     INTEGER NOT NULL DEFAULT 0 CHECK (standard_allowance >= 0),
    child_amount           INTEGER NOT NULL DEFAULT 0 CHECK (child_amount >= 0),
    housing                INTEGER NOT NULL DEFAULT 0 CHECK (housing >= 0),
    lcwra_element          INTEGER NOT NULL DEFAULT 0 CHECK (lcwra_element >= 0),
    work_allowance_applied INTEGER NOT NULL DEFAULT 0 CHECK (work_allowance_applied >= 0),  -- 0 if none
    earnings               INTEGER NOT NULL DEFAULT 0 CHECK (earnings >= 0),
    earnings_deduction     INTEGER NOT NULL DEFAULT 0 CHECK (earnings_deduction >= 0),     -- 55% above work allowance
    other_deductions       INTEGER NOT NULL DEFAULT 0 CHECK (other_deductions >= 0),       -- advances, overpayments
    total                  INTEGER NOT NULL CHECK (total >= 0),                            -- never below 0
    CHECK (period_end > period_start),
    UNIQUE (claimant_id, period_start)
);

-- Journal messages, in and out. Status follows the lifecycle in PLAN.md section 2,
-- plus needs_human and manual_reply used by the graph (day 2) and the API (day 4).
CREATE TABLE journal_messages (
    id            INTEGER PRIMARY KEY,
    claimant_id   INTEGER NOT NULL REFERENCES claimants(id),
    direction     TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    body          TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'received'
        CHECK (status IN ('received', 'triaged', 'drafting', 'reviewed', 'awaiting_approval',
                          'approved', 'edited', 'posted', 'rejected', 'manual_reply',
                          'needs_human', 'failed')),
    failed_reason TEXT,                                               -- short code, set when status is failed
    handoff_reason TEXT,                                              -- why it needs a person (status needs_human)
    decided_by    TEXT,                                               -- case manager who approved, edited or rejected
    decided_at    TEXT,
    decision_reason TEXT,                                             -- optional reason given when rejecting
    created_at    TEXT NOT NULL,
    replies_to    INTEGER REFERENCES journal_messages(id),            -- outgoing: the message it answers
    CHECK (direction = 'out' OR replies_to IS NULL)
);

-- Issues found by triage in an incoming message.
CREATE TABLE issues (
    id            INTEGER PRIMARY KEY,
    message_id    INTEGER NOT NULL REFERENCES journal_messages(id),
    type          TEXT NOT NULL CHECK (type IN ('payment_query', 'change_of_rent', 'health', 'other')),
    summary       TEXT NOT NULL,
    quoted_span   TEXT NOT NULL,                                      -- the words in the message this issue comes from
    vulnerability INTEGER NOT NULL CHECK (vulnerability IN (0, 1)),
    confidence    REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    status        TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'drafted', 'handed_off', 'failed'))
);

-- Draft replies written by the agents.
CREATE TABLE drafts (
    id             INTEGER PRIMARY KEY,
    message_id     INTEGER NOT NULL REFERENCES journal_messages(id),
    body           TEXT NOT NULL,
    citations      TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(citations)),  -- JSON list
    reviewer_notes TEXT,                                              -- JSON list of the reviewer's checks
    created_at     TEXT NOT NULL
);

-- The pending queue. Agents only ever write here; a case manager approves or rejects.
CREATE TABLE proposed_changes (
    id                INTEGER PRIMARY KEY,
    claimant_id       INTEGER NOT NULL REFERENCES claimants(id),
    message_id        INTEGER REFERENCES journal_messages(id),       -- the case it came from, set by the server
    issue_id          INTEGER REFERENCES issues(id),                 -- optional: the agent may give it
    field             TEXT NOT NULL,
    old_value         TEXT,
    new_value         TEXT NOT NULL,
    evidence_required TEXT,
    status            TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at        TEXT NOT NULL,
    decided_at        TEXT,
    CHECK ((status = 'pending') = (decided_at IS NULL))
);

-- Case scoping: one token per agent per message run. The MCP server looks it up on every tool call.
CREATE TABLE case_tokens (
    token       TEXT PRIMARY KEY,                                     -- random, long
    message_id  INTEGER NOT NULL REFERENCES journal_messages(id),
    claimant_id INTEGER NOT NULL REFERENCES claimants(id),
    agent       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    CHECK (expires_at > created_at)
);

-- One row per agent run: what it cost and how it ended.
CREATE TABLE agent_runs (
    id            INTEGER PRIMARY KEY,
    message_id    INTEGER REFERENCES journal_messages(id),
    agent         TEXT NOT NULL,                                      -- triage, payment, change, health, guidance, reviewer
    model         TEXT NOT NULL,
    effort        TEXT,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd      REAL NOT NULL DEFAULT 0,
    latency_ms    INTEGER NOT NULL DEFAULT 0,
    tool_calls    TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(tool_calls)),  -- JSON list of tool names
    outcome       TEXT NOT NULL CHECK (outcome IN ('answered', 'handed_off', 'failed', 'refused')),
    created_at    TEXT NOT NULL
);

-- Every tool call and every decision. IDs and action names only: never message text or health details.
CREATE TABLE audit_log (
    id          INTEGER PRIMARY KEY,
    actor       TEXT NOT NULL,                                        -- agent name or case manager
    action      TEXT NOT NULL,                                        -- tool or decision name
    target      TEXT,                                                 -- e.g. 'claimant:7', 'proposed_change:3', 'draft:5'
    message_id  INTEGER REFERENCES journal_messages(id),
    claimant_id INTEGER REFERENCES claimants(id),
    result      TEXT NOT NULL CHECK (result IN ('allowed', 'refused', 'error')),
    reason      TEXT,                                                 -- short code or detail, e.g. 'wrong_claimant',
                                                                      -- 'issues=2 vulnerable=no', 'housing_costs: 65000 -> 69000'
    timestamp   TEXT NOT NULL
);

CREATE INDEX idx_statements_claimant ON statements(claimant_id);
CREATE INDEX idx_messages_claimant   ON journal_messages(claimant_id);
CREATE INDEX idx_messages_status     ON journal_messages(status);
CREATE INDEX idx_issues_message      ON issues(message_id);
CREATE INDEX idx_changes_status      ON proposed_changes(status);
CREATE INDEX idx_runs_message        ON agent_runs(message_id);
CREATE INDEX idx_audit_message       ON audit_log(message_id);
