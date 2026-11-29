-- SQLite 方言: 实例费用落账基准 (v0010)
-- instances.session_cost_usd: CLI 上次 result 报出的"会话内累计费用"。
-- result.total_cost_usd 在单会话内单调累计、新会话归零重来, 故它是算增量的基准,
-- 必须跨进程重启存活 —— 只放内存会在重启后把整段会话费用重复计入 total_cost_usd。
--
-- 不用 IF NOT EXISTS: SQLite 的 ALTER TABLE ADD COLUMN 不支持该子句。

ALTER TABLE instances ADD COLUMN session_cost_usd REAL NOT NULL DEFAULT 0.0;