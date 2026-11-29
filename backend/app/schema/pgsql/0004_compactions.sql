-- PostgreSQL 方言: 上下文压缩记录 (v0004)
-- 每次 compact 尝试一行: status=running 表示进行中, 终态为 success/failed/interrupted。
-- compact_boundary 的完整元数据与结束 status 帧原文收敛在 payload (JSON 文本),
-- 高频查询字段 (tokens/耗时/摘要) 单独成列。
--
-- 注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号。

CREATE TABLE IF NOT EXISTS compactions (
    id                  BIGSERIAL PRIMARY KEY,
    instance_id         TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'running',
    -- trigger_type: 协议字段 trigger 的落库名 (TRIGGER 是 PG 关键字)
    trigger_type        TEXT,
    started_at          TEXT NOT NULL,
    completed_at        TEXT,
    pre_tokens          INTEGER,
    post_tokens         INTEGER,
    dropped_tokens      INTEGER,
    duration_ms         INTEGER,
    messages_summarized INTEGER,
    precomputed         INTEGER,
    -- boundary_seen: compact_boundary 是否已落账 (幂等去重)
    boundary_seen       INTEGER NOT NULL DEFAULT 0,
    summary             TEXT,
    summary_seq         INTEGER,
    summary_repeats     INTEGER NOT NULL DEFAULT 0,
    error               TEXT,
    payload             TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_compactions_instance ON compactions(instance_id, id);
