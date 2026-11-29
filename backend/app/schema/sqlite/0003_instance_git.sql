-- SQLite 方言: 实例项目来源 (v0003)
-- git_url / git_branch 记录实例项目目录是从哪个 git 远端克隆而来;
-- 为 NULL 表示 project_path 是用户指定的本地已有目录 (非 git 克隆来源)。
--
-- 不用 IF NOT EXISTS: SQLite 的 ALTER TABLE ADD COLUMN 不支持该子句, 幂等由迁移引擎
-- 的版本表保证 (已应用的版本直接跳过, 见 storage/migration.py)。

ALTER TABLE instances ADD COLUMN git_url TEXT;
ALTER TABLE instances ADD COLUMN git_branch TEXT;
