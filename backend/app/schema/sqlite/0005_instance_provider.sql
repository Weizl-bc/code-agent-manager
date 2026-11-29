-- SQLite 方言: 实例所用 Provider (v0005)
-- provider_id 指向 config/providers.json 里的 Provider 配置;
-- 为 NULL 表示实例启动时未配置任何 Provider, 子进程沿用后端进程环境。
--
-- 不用 IF NOT EXISTS: SQLite 的 ALTER TABLE ADD COLUMN 不支持该子句, 幂等由迁移引擎
-- 的版本表保证 (已应用的版本直接跳过, 见 storage/migration.py)。

ALTER TABLE instances ADD COLUMN provider_id TEXT;
