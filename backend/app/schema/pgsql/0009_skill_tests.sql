-- PostgreSQL 方言: Skill 测试框架 (v0009)
-- 与 sqlite 同构。时间/JSON 一律 TEXT。
-- 注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号。

CREATE TABLE IF NOT EXISTS skill_tests (
    id                TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    skill_slug        TEXT NOT NULL,
    skill_name        TEXT NOT NULL DEFAULT '',
    skill_description TEXT NOT NULL DEFAULT '',
    skill_source      TEXT NOT NULL DEFAULT 'inline',
    skill_text        TEXT NOT NULL DEFAULT '',
    params            TEXT NOT NULL DEFAULT '{}',
    template          TEXT NOT NULL DEFAULT '',
    rendered_prompt   TEXT NOT NULL DEFAULT '',
    instance_id       TEXT,
    workspace_path    TEXT NOT NULL DEFAULT '',
    status            TEXT NOT NULL DEFAULT 'preparing',
    error             TEXT,
    warnings          TEXT NOT NULL DEFAULT '[]',
    evidence          TEXT NOT NULL DEFAULT '{}',
    verdict           TEXT NOT NULL DEFAULT 'pending',
    verdict_note      TEXT NOT NULL DEFAULT '',
    cost_usd          DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    num_turns         INTEGER NOT NULL DEFAULT 0,
    provider_id       TEXT,
    model             TEXT,
    created_at        TEXT NOT NULL,
    started_at        TEXT,
    finished_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_skill_tests_status ON skill_tests(status, created_at);
CREATE INDEX IF NOT EXISTS idx_skill_tests_instance ON skill_tests(instance_id);