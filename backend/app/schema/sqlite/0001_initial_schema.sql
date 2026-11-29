-- SQLite 方言初版结构 (v0001)
-- 时间统一 TEXT 存 ISO-8601, JSON 统一 TEXT 存 json.dumps(ensure_ascii=False)。
-- 全部 DDL 带 IF NOT EXISTS, 迁移重跑幂等。

-- 实例元数据
CREATE TABLE IF NOT EXISTS instances (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    project_path     TEXT NOT NULL,
    permission_mode  TEXT NOT NULL DEFAULT 'default',
    status           TEXT NOT NULL DEFAULT 'idle',
    pid              INTEGER,
    session_id       TEXT,
    model            TEXT,
    total_cost_usd   REAL    NOT NULL DEFAULT 0.0,
    num_turns        INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL,
    last_active_at   TEXT NOT NULL
);

-- 事件日志: seq 每实例递增, 重启从 MAX(seq) 续增
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    instance_id TEXT NOT NULL,
    seq         INTEGER NOT NULL,
    msg_type    TEXT NOT NULL,
    subtype     TEXT,
    created_at  TEXT NOT NULL,
    data        TEXT NOT NULL DEFAULT '{}',
    UNIQUE (instance_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_events_instance ON events(instance_id, seq);

-- 子任务记录: 历史保留, 内存 tasks 只是"当前轮缓存"
CREATE TABLE IF NOT EXISTS tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    instance_id  TEXT NOT NULL,
    task_id      TEXT NOT NULL,
    tool_use_id  TEXT,
    status       TEXT NOT NULL DEFAULT 'running',
    started_at   TEXT,
    updated_at   TEXT,
    completed_at TEXT,
    payload      TEXT NOT NULL DEFAULT '{}',
    UNIQUE (instance_id, task_id)
);
CREATE INDEX IF NOT EXISTS idx_tasks_instance ON tasks(instance_id, status);

-- 审批: status='pending' 为挂起, 'allow'/'deny' 为历史
CREATE TABLE IF NOT EXISTS approvals (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    instance_id            TEXT NOT NULL,
    request_id             TEXT NOT NULL,
    tool_name              TEXT NOT NULL,
    description            TEXT,
    input                  TEXT NOT NULL DEFAULT '{}',
    permission_suggestions TEXT NOT NULL DEFAULT '[]',
    received_at            TEXT NOT NULL,
    status                 TEXT NOT NULL DEFAULT 'pending',
    resolved_at            TEXT,
    message                TEXT,
    UNIQUE (instance_id, request_id)
);
CREATE INDEX IF NOT EXISTS idx_approvals_pending ON approvals(instance_id, status);