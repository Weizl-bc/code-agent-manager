-- SQLite 方言: Skill 测试框架 (v0009)
-- 一次 skill 测试运行是一等实体; 绑定独立实例与独立工作区。
-- 时间 TEXT (ISO-8601), JSON 文本 (json.dumps(ensure_ascii=False))。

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
    cost_usd          REAL NOT NULL DEFAULT 0.0,
    num_turns         INTEGER NOT NULL DEFAULT 0,
    provider_id       TEXT,
    model             TEXT,
    created_at        TEXT NOT NULL,
    started_at        TEXT,
    finished_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_skill_tests_status ON skill_tests(status, created_at);
CREATE INDEX IF NOT EXISTS idx_skill_tests_instance ON skill_tests(instance_id);