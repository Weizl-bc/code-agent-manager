-- PostgreSQL 方言: Skill 迭代测试框架 (v0011)
-- 与 sqlite 同构。时间/JSON 一律 TEXT。
-- 注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号。

CREATE TABLE IF NOT EXISTS skill_iterations (
    id                  TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    slug                TEXT NOT NULL DEFAULT '',
    description         TEXT NOT NULL DEFAULT '',
    param_keys          TEXT NOT NULL DEFAULT '[]',
    template            TEXT NOT NULL DEFAULT '',
    skill_source        TEXT NOT NULL DEFAULT 'inline',
    default_provider_id TEXT,
    default_model       TEXT,
    timeout_seconds     INTEGER NOT NULL DEFAULT 600,
    judge_enabled       INTEGER NOT NULL DEFAULT 1,
    judge_provider_id   TEXT,
    judge_model         TEXT,
    judge_rubric        TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skill_versions (
    id            TEXT PRIMARY KEY,
    iteration_id  TEXT NOT NULL,
    version       INTEGER NOT NULL,
    skill_text    TEXT NOT NULL DEFAULT '',
    skill_name    TEXT NOT NULL DEFAULT '',
    skill_slug    TEXT NOT NULL DEFAULT '',
    change_note   TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    UNIQUE (iteration_id, version)
);
CREATE INDEX IF NOT EXISTS idx_skill_versions_iteration ON skill_versions(iteration_id);

CREATE TABLE IF NOT EXISTS skill_test_sets (
    id            TEXT PRIMARY KEY,
    iteration_id  TEXT NOT NULL,
    name          TEXT NOT NULL,
    description   TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_skill_test_sets_iteration ON skill_test_sets(iteration_id);

CREATE TABLE IF NOT EXISTS skill_test_cases (
    id            TEXT PRIMARY KEY,
    test_set_id   TEXT NOT NULL,
    name          TEXT NOT NULL DEFAULT '',
    params        TEXT NOT NULL DEFAULT '{}',
    expected      TEXT NOT NULL DEFAULT '',
    sort_order    INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_skill_test_cases_set ON skill_test_cases(test_set_id);

CREATE TABLE IF NOT EXISTS skill_test_batches (
    id              TEXT PRIMARY KEY,
    iteration_id    TEXT NOT NULL,
    version_id      TEXT NOT NULL,
    test_set_id     TEXT NOT NULL,
    case_ids        TEXT NOT NULL DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'preparing',
    total_cases     INTEGER NOT NULL DEFAULT 0,
    finished_cases  INTEGER NOT NULL DEFAULT 0,
    provider_id     TEXT,
    model           TEXT,
    timeout_seconds INTEGER NOT NULL DEFAULT 600,
    error           TEXT,
    created_at      TEXT NOT NULL,
    started_at      TEXT,
    finished_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_skill_test_batches_iteration ON skill_test_batches(iteration_id);
CREATE INDEX IF NOT EXISTS idx_skill_test_batches_version_set ON skill_test_batches(version_id, test_set_id);

ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS iteration_id TEXT;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS version_id TEXT;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS test_set_id TEXT;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS case_id TEXT;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS batch_id TEXT;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS input_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS output_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS cache_read_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS cache_creation_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS duration_ms INTEGER NOT NULL DEFAULT 0;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS final_output TEXT NOT NULL DEFAULT '';
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS score DOUBLE PRECISION;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS score_reason TEXT NOT NULL DEFAULT '';
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS scored_by TEXT;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS judge_error TEXT;
ALTER TABLE skill_tests ADD COLUMN IF NOT EXISTS judged_at TEXT;
CREATE INDEX IF NOT EXISTS idx_skill_tests_iteration ON skill_tests(iteration_id);
CREATE INDEX IF NOT EXISTS idx_skill_tests_batch ON skill_tests(batch_id);