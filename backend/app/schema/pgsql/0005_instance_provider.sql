-- PostgreSQL 方言: 实例所用 Provider (v0005)
-- provider_id 指向 config/providers.json 里的 Provider 配置;
-- 为 NULL 表示实例启动时未配置任何 Provider, 子进程沿用后端进程环境。
--
-- 注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号。

ALTER TABLE instances ADD COLUMN IF NOT EXISTS provider_id TEXT;
