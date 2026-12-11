-- 0001_initial: full DeskAgent schema (17 tables).
-- Timestamps are UTC ISO-8601 strings, e.g. 2026-11-30T16:34:12.345Z
-- This file runs inside one transaction managed by the migrator.

-- ───────────────────────── Users & settings ─────────────────────────
CREATE TABLE users (
    id              INTEGER PRIMARY KEY,
    username        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name    TEXT,
    role            TEXT NOT NULL DEFAULT 'owner'
                    CHECK (role IN ('owner', 'operator', 'viewer')),
    password_hash   TEXT,
    is_active       INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    last_login_at   TEXT
);

CREATE TABLE agent_settings (
    key             TEXT PRIMARY KEY,
    value_json      TEXT NOT NULL,
    value_type      TEXT NOT NULL CHECK (value_type IN ('str', 'int', 'float', 'bool', 'json')),
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_by      TEXT NOT NULL DEFAULT 'system'
);

CREATE TABLE ai_providers (
    id              INTEGER PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    provider_type   TEXT NOT NULL
                    CHECK (provider_type IN ('openai', 'anthropic', 'gemini', 'openai_compatible')),
    base_url        TEXT,
    default_model   TEXT,
    secret_name     TEXT,             -- name of the key in Windows Credential Manager, never the key
    is_enabled      INTEGER NOT NULL DEFAULT 1 CHECK (is_enabled IN (0, 1)),
    is_default      INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
    priority        INTEGER NOT NULL DEFAULT 100,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE UNIQUE INDEX ux_ai_providers_single_default ON ai_providers (is_default) WHERE is_default = 1;

-- ───────────────────────── Human-speed profiles ─────────────────────────
CREATE TABLE speed_profiles (
    id                  INTEGER PRIMARY KEY,
    name                TEXT NOT NULL UNIQUE,
    display_name        TEXT NOT NULL,
    is_builtin          INTEGER NOT NULL DEFAULT 0 CHECK (is_builtin IN (0, 1)),
    mouse_smoothness    INTEGER NOT NULL CHECK (mouse_smoothness BETWEEN 0 AND 100),
    typing_variation    INTEGER NOT NULL CHECK (typing_variation BETWEEN 0 AND 100),
    pause_intensity     INTEGER NOT NULL CHECK (pause_intensity BETWEEN 0 AND 100),
    description         TEXT,
    updated_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE application_profiles (
    id                  INTEGER PRIMARY KEY,
    app_name            TEXT NOT NULL,
    process_name        TEXT NOT NULL UNIQUE COLLATE NOCASE,   -- e.g. EXCEL.EXE
    speed_profile_id    INTEGER REFERENCES speed_profiles (id) ON DELETE SET NULL,
    typing_mode         TEXT NOT NULL DEFAULT 'auto' CHECK (typing_mode IN ('type', 'clipboard', 'auto')),
    extra_delay_ms      INTEGER NOT NULL DEFAULT 0 CHECK (extra_delay_ms >= 0),
    notes               TEXT,
    created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX ix_application_profiles_speed ON application_profiles (speed_profile_id);

-- ───────────────────────── Work sessions ─────────────────────────
CREATE TABLE automation_sessions (
    id                  INTEGER PRIMARY KEY,
    name                TEXT,
    status              TEXT NOT NULL DEFAULT 'scheduled'
                        CHECK (status IN ('scheduled', 'active', 'on_break', 'paused', 'stopped', 'completed')),
    total_duration_min  INTEGER CHECK (total_duration_min IS NULL OR total_duration_min > 0),
    work_block_min      INTEGER CHECK (work_block_min IS NULL OR work_block_min > 0),
    break_min           INTEGER CHECK (break_min IS NULL OR break_min >= 0),
    max_task_min        INTEGER CHECK (max_task_min IS NULL OR max_task_min > 0),
    schedule_start      TEXT,          -- HH:MM local time
    schedule_end        TEXT,
    resume_mode         TEXT NOT NULL DEFAULT 'automatic' CHECK (resume_mode IN ('automatic', 'manual')),
    break_mode          TEXT NOT NULL DEFAULT 'safe' CHECK (break_mode IN ('safe', 'finish_task')),
    daily_report        INTEGER NOT NULL DEFAULT 1 CHECK (daily_report IN (0, 1)),
    started_at          TEXT,
    ended_at            TEXT,
    created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX ix_automation_sessions_status ON automation_sessions (status);

CREATE TABLE break_schedules (
    id              INTEGER PRIMARY KEY,
    session_id      INTEGER NOT NULL REFERENCES automation_sessions (id) ON DELETE CASCADE,
    kind            TEXT NOT NULL CHECK (kind IN ('work', 'break')),
    planned_start   TEXT NOT NULL,
    planned_end     TEXT NOT NULL,
    actual_start    TEXT,
    actual_end      TEXT,
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'in_progress', 'done', 'skipped')),
    notes           TEXT
);
CREATE INDEX ix_break_schedules_session ON break_schedules (session_id, planned_start);

-- ───────────────────────── Telegram ─────────────────────────
CREATE TABLE telegram_users (
    id                  INTEGER PRIMARY KEY,
    telegram_user_id    INTEGER NOT NULL UNIQUE,
    username            TEXT,
    display_name        TEXT,
    linked_user_id      INTEGER REFERENCES users (id) ON DELETE SET NULL,
    is_authorised       INTEGER NOT NULL DEFAULT 0 CHECK (is_authorised IN (0, 1)),
    can_approve         INTEGER NOT NULL DEFAULT 0 CHECK (can_approve IN (0, 1)),
    created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    last_seen_at        TEXT
);

-- ───────────────────────── Tasks ─────────────────────────
CREATE TABLE tasks (
    id                      INTEGER PRIMARY KEY,
    uuid                    TEXT NOT NULL UNIQUE,
    title                   TEXT NOT NULL,
    instruction             TEXT NOT NULL,
    status                  TEXT NOT NULL DEFAULT 'queued'
                            CHECK (status IN ('queued', 'planning', 'running', 'waiting_for_approval',
                                              'paused', 'recovering', 'completed', 'failed', 'cancelled')),
    priority                INTEGER NOT NULL DEFAULT 5 CHECK (priority BETWEEN 1 AND 10),
    source                  TEXT NOT NULL CHECK (source IN ('desktop', 'telegram', 'api', 'scheduler', 'cli')),
    requested_by_user_id    INTEGER REFERENCES users (id) ON DELETE SET NULL,
    telegram_user_ref       INTEGER REFERENCES telegram_users (id) ON DELETE SET NULL,
    session_id              INTEGER REFERENCES automation_sessions (id) ON DELETE SET NULL,
    parent_task_id          INTEGER REFERENCES tasks (id) ON DELETE SET NULL,
    ai_provider_id          INTEGER REFERENCES ai_providers (id) ON DELETE SET NULL,
    ai_model                TEXT,
    result_summary          TEXT,
    error_class             TEXT,
    error_message           TEXT,
    retry_count             INTEGER NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
    max_retries             INTEGER NOT NULL DEFAULT 3 CHECK (max_retries >= 0),
    timeout_seconds         INTEGER CHECK (timeout_seconds IS NULL OR timeout_seconds > 0),
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    started_at              TEXT,
    finished_at             TEXT
);
CREATE INDEX ix_tasks_status_priority ON tasks (status, priority, created_at);
CREATE INDEX ix_tasks_created ON tasks (created_at);
CREATE INDEX ix_tasks_session ON tasks (session_id);
CREATE INDEX ix_tasks_parent ON tasks (parent_task_id);

CREATE TABLE task_steps (
    id              INTEGER PRIMARY KEY,
    task_id         INTEGER NOT NULL REFERENCES tasks (id) ON DELETE CASCADE,
    step_index      INTEGER NOT NULL CHECK (step_index >= 0),
    description     TEXT NOT NULL,
    tool_name       TEXT,
    arguments_json  TEXT,
    risk_level      TEXT NOT NULL DEFAULT 'read'
                    CHECK (risk_level IN ('read', 'write', 'destructive', 'external', 'financial', 'security')),
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'running', 'succeeded', 'failed', 'skipped',
                                      'cancelled', 'waiting_for_approval')),
    verification    TEXT,           -- how success will be checked
    observation     TEXT,           -- what actually happened
    attempt         INTEGER NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    started_at      TEXT,
    finished_at     TEXT,
    UNIQUE (task_id, step_index)
);

CREATE TABLE task_logs (
    id          INTEGER PRIMARY KEY,
    task_id     INTEGER NOT NULL REFERENCES tasks (id) ON DELETE CASCADE,
    step_id     INTEGER REFERENCES task_steps (id) ON DELETE SET NULL,
    level       TEXT NOT NULL CHECK (level IN ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')),
    event       TEXT NOT NULL,
    message     TEXT NOT NULL,
    data_json   TEXT,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX ix_task_logs_task ON task_logs (task_id, created_at);
CREATE INDEX ix_task_logs_created ON task_logs (created_at);

CREATE TABLE task_checkpoints (
    id                      INTEGER PRIMARY KEY,
    task_id                 INTEGER NOT NULL REFERENCES tasks (id) ON DELETE CASCADE,
    sequence                INTEGER NOT NULL CHECK (sequence >= 1),
    completed_steps_json    TEXT NOT NULL DEFAULT '[]',
    pending_steps_json      TEXT NOT NULL DEFAULT '[]',
    context_json            TEXT NOT NULL DEFAULT '{}',
    git_commit              TEXT,
    is_verified             INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (task_id, sequence)
);

CREATE TABLE telegram_messages (
    id                  INTEGER PRIMARY KEY,
    telegram_user_id    INTEGER NOT NULL,     -- raw ID, also logged for refused senders
    telegram_user_ref   INTEGER REFERENCES telegram_users (id) ON DELETE SET NULL,
    chat_id             INTEGER,
    direction           TEXT NOT NULL CHECK (direction IN ('inbound', 'outbound')),
    message_type        TEXT NOT NULL CHECK (message_type IN ('text', 'command', 'voice', 'document', 'photo', 'other')),
    content             TEXT,
    task_id             INTEGER REFERENCES tasks (id) ON DELETE SET NULL,
    was_authorised      INTEGER NOT NULL DEFAULT 0 CHECK (was_authorised IN (0, 1)),
    created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX ix_telegram_messages_created ON telegram_messages (created_at);
CREATE INDEX ix_telegram_messages_task ON telegram_messages (task_id);

CREATE TABLE file_records (
    id              INTEGER PRIMARY KEY,
    task_id         INTEGER REFERENCES tasks (id) ON DELETE SET NULL,  -- files outlive task rows
    path            TEXT NOT NULL,
    original_path   TEXT,
    role            TEXT NOT NULL CHECK (role IN ('input', 'output', 'backup', 'upload', 'download', 'temp')),
    sha256          TEXT,
    size_bytes      INTEGER CHECK (size_bytes IS NULL OR size_bytes >= 0),
    mime_type       TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX ix_file_records_task ON file_records (task_id);
CREATE INDEX ix_file_records_path ON file_records (path);

CREATE TABLE approval_requests (
    id                  INTEGER PRIMARY KEY,
    task_id             INTEGER NOT NULL REFERENCES tasks (id) ON DELETE CASCADE,
    step_id             INTEGER REFERENCES task_steps (id) ON DELETE SET NULL,
    action_type         TEXT NOT NULL
                        CHECK (action_type IN ('write', 'destructive', 'external', 'financial', 'security')),
    summary             TEXT NOT NULL,
    details_json        TEXT,
    status              TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'approved', 'rejected', 'expired', 'cancelled')),
    requested_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    expires_at          TEXT,
    decided_at          TEXT,
    decided_by          TEXT,
    decision_channel    TEXT CHECK (decision_channel IS NULL OR decision_channel IN ('desktop', 'telegram', 'api'))
);
CREATE INDEX ix_approval_requests_status ON approval_requests (status, requested_at);
CREATE INDEX ix_approval_requests_task ON approval_requests (task_id);

-- ───────────────────────── Audit & memory ─────────────────────────
CREATE TABLE audit_logs (
    id              INTEGER PRIMARY KEY,
    occurred_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    actor           TEXT NOT NULL,
    source          TEXT NOT NULL,
    action          TEXT NOT NULL,
    target          TEXT,
    outcome         TEXT NOT NULL CHECK (outcome IN ('success', 'failure', 'denied', 'pending')),
    details_json    TEXT
);
CREATE INDEX ix_audit_logs_occurred ON audit_logs (occurred_at);
CREATE INDEX ix_audit_logs_action ON audit_logs (action);

-- The audit trail can be trimmed by retention but never edited.
CREATE TRIGGER trg_audit_logs_no_update
BEFORE UPDATE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'audit_logs is append-only');
END;

CREATE TABLE memory_records (
    id              INTEGER PRIMARY KEY,
    scope           TEXT NOT NULL CHECK (scope IN ('global', 'project', 'task', 'user_preference')),
    project_key     TEXT,
    task_id         INTEGER REFERENCES tasks (id) ON DELETE SET NULL,
    kind            TEXT NOT NULL DEFAULT 'note',
    content         TEXT NOT NULL,
    tags            TEXT,
    importance      INTEGER NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    last_used_at    TEXT
);
CREATE INDEX ix_memory_records_scope ON memory_records (scope, project_key);
CREATE INDEX ix_memory_records_task ON memory_records (task_id);

-- ───────────────────────── Seed data ─────────────────────────
INSERT INTO speed_profiles (name, display_name, is_builtin, mouse_smoothness, typing_variation, pause_intensity, description) VALUES
    ('slow',   'Slow',       1, 80, 30, 85, 'Deliberate movement and long pauses; best for slow or heavy applications.'),
    ('normal', 'Normal',     1, 50, 25, 40, 'Balanced speed for everyday applications.'),
    ('human',  'Human-like', 1, 46, 50, 60, 'Default. Smooth, natural-feeling interaction.'),
    ('fast',   'Fast',       1, 20, 10, 15, 'Quick interaction for responsive applications.'),
    ('custom', 'Custom',     1, 46, 50, 60, 'User-defined values.');

INSERT INTO agent_settings (key, value_json, value_type) VALUES
    ('speed.active_profile', '"human"', 'str'),
    ('ui.theme',             '"dark"',  'str'),
    ('session.break_mode',   '"safe"',  'str'),
    ('setup.completed',      'false',   'bool');
