-- SQLite 方言: Skill 迭代测试框架 (v0011)
-- 迭代任务 / 版本 / 测试集 / 用例 / 批次; 并扩展 skill_tests 落归属、指标与评分。
-- 时间 TEXT (ISO-8601), JSON 文本 (json.dumps(ensure_ascii=False))。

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

ALTER TABLE skill_tests ADD COLUMN iteration_id TEXT;
ALTER TABLE skill_tests ADD COLUMN version_id TEXT;
ALTER TABLE skill_tests ADD COLUMN test_set_id TEXT;
ALTER TABLE skill_tests ADD COLUMN case_id TEXT;
ALTER TABLE skill_tests ADD COLUMN batch_id TEXT;
ALTER TABLE skill_tests ADD COLUMN input_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE skill_tests ADD COLUMN output_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE skill_tests ADD COLUMN cache_read_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE skill_tests ADD COLUMN cache_creation_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE skill_tests ADD COLUMN duration_ms INTEGER NOT NULL DEFAULT 0;
ALTER TABLE skill_tests ADD COLUMN final_output TEXT NOT NULL DEFAULT '';
ALTER TABLE skill_tests ADD COLUMN score REAL;
ALTER TABLE skill_tests ADD COLUMN score_reason TEXT NOT NULL DEFAULT '';
ALTER TABLE skill_tests ADD COLUMN scored_by TEXT;
ALTER TABLE skill_tests ADD COLUMN judge_error TEXT;
ALTER TABLE skill_tests ADD COLUMN judged_at TEXT;
CREATE INDEX IF NOT EXISTS idx_skill_tests_iteration ON skill_tests(iteration_id);
CREATE INDEX IF NOT EXISTS idx_skill_tests_batch ON skill_tests(batch_id);