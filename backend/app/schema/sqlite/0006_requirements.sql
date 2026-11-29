-- SQLite 方言: 需求编排 (v0006)
-- 需求是一等实体; instances 通过 requirement_id/parent_instance_id 归属到需求。
-- 时间 TEXT (ISO-8601), JSON 文本 (json.dumps(ensure_ascii=False))。
--
-- 不用 IF NOT EXISTS: SQLite 的 ALTER TABLE ADD COLUMN 不支持该子句, 幂等由迁移引擎
-- 的版本表保证 (已应用的版本直接跳过, 见 storage/migration.py)。

CREATE TABLE IF NOT EXISTS requirements (
    id                                TEXT PRIMARY KEY,
    title                             TEXT NOT NULL,
    description                       TEXT NOT NULL DEFAULT '',
    status                            TEXT NOT NULL DEFAULT 'draft',
    workspace_path                    TEXT NOT NULL DEFAULT '',
    git_url                           TEXT,
    git_branch                        TEXT,
    orchestrator_instance_id          TEXT,
    plan                              TEXT NOT NULL DEFAULT '',
    summary                           TEXT NOT NULL DEFAULT '',
    default_provider_id               TEXT,
    default_model                     TEXT,
    default_permission_mode           TEXT NOT NULL DEFAULT 'default',
    default_skills                    TEXT NOT NULL DEFAULT '[]',
    allow_orchestrator_create_children INTEGER NOT NULL DEFAULT 0,
    max_children                      INTEGER NOT NULL DEFAULT 8,
    orchestrator_token_hash           TEXT,
    brief_sent_at                     TEXT,
    created_at                        TEXT NOT NULL,
    updated_at                        TEXT NOT NULL,
    completed_at                      TEXT
);
CREATE INDEX IF NOT EXISTS idx_requirements_status ON requirements(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_requirements_updated ON requirements(updated_at);

CREATE TABLE IF NOT EXISTS requirement_events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    requirement_id TEXT NOT NULL,
    seq            INTEGER NOT NULL,
    event_type     TEXT NOT NULL,
    data           TEXT NOT NULL DEFAULT '{}',
    created_at     TEXT NOT NULL,
    UNIQUE (requirement_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_requirement_events_req ON requirement_events(requirement_id, seq);

ALTER TABLE instances ADD COLUMN requirement_id TEXT;
ALTER TABLE instances ADD COLUMN parent_instance_id TEXT;
ALTER TABLE instances ADD COLUMN instance_role TEXT NOT NULL DEFAULT 'standalone';
ALTER TABLE instances ADD COLUMN worker_role TEXT;
ALTER TABLE instances ADD COLUMN task_status TEXT NOT NULL DEFAULT 'none';
ALTER TABLE instances ADD COLUMN task_brief TEXT;

CREATE INDEX IF NOT EXISTS idx_instances_requirement ON instances(requirement_id, instance_role);
