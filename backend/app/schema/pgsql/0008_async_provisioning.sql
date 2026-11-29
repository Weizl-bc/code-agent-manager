-- PostgreSQL 方言: 异步创建/准备状态 (v0008)
-- 与 sqlite 同构。
--
-- 注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号。

ALTER TABLE requirements ADD COLUMN IF NOT EXISTS provisioning INTEGER NOT NULL DEFAULT 0;
ALTER TABLE requirements ADD COLUMN IF NOT EXISTS provision_error TEXT;
ALTER TABLE instances ADD COLUMN IF NOT EXISTS start_error TEXT;
