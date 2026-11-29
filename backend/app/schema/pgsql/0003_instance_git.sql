-- PostgreSQL 方言: 实例项目来源 (v0003)
-- git_url / git_branch 记录实例项目目录是从哪个 git 远端克隆而来;
-- 为 NULL 表示 project_path 是用户指定的本地已有目录 (非 git 克隆来源)。
--
-- 注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号。

ALTER TABLE instances ADD COLUMN IF NOT EXISTS git_url TEXT;
ALTER TABLE instances ADD COLUMN IF NOT EXISTS git_branch TEXT;
