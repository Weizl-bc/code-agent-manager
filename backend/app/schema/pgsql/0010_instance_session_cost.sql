-- PostgreSQL 方言: 实例费用落账基准 (v0010)
-- 与 sqlite 同构, 仅浮点类型差异。
--
-- 注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号。

ALTER TABLE instances ADD COLUMN IF NOT EXISTS session_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0;