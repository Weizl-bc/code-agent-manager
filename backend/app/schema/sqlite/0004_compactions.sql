-- SQLite 方言: 上下文压缩记录 (v0004)
-- 与 pgsql 同构; 时间 TEXT (ISO-8601), payload 为 JSON 文本。

CREATE TABLE IF NOT EXISTS compactions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    instance_id         TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'running',
    trigger_type        TEXT,
    started_at          TEXT NOT NULL,
    completed_at        TEXT,
    pre_tokens          INTEGER,
    post_tokens         INTEGER,
    dropped_tokens      INTEGER,
    duration_ms         INTEGER,
    messages_summarized INTEGER,
    precomputed         INTEGER,
    boundary_seen       INTEGER NOT NULL DEFAULT 0,
    summary             TEXT,
    summary_seq         INTEGER,
    summary_repeats     INTEGER NOT NULL DEFAULT 0,
    error               TEXT,
    payload             TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_compactions_instance ON compactions(instance_id, id);
