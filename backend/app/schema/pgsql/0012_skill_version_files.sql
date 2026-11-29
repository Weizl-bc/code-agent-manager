-- PostgreSQL 方言: Skill 版本文件清单 (v0012)
-- 与 sqlite 同构。注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号。

CREATE TABLE IF NOT EXISTS skill_version_files (
    id          TEXT PRIMARY KEY,
    version_id  TEXT NOT NULL,
    path        TEXT NOT NULL,
    size        INTEGER NOT NULL DEFAULT 0,
    encoding    TEXT NOT NULL DEFAULT 'text',
    created_at  TEXT NOT NULL,
    UNIQUE (version_id, path)
);
CREATE INDEX IF NOT EXISTS idx_skill_version_files_version ON skill_version_files(version_id);