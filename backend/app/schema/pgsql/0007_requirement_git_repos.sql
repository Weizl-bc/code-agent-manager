-- PostgreSQL 方言: 需求的多 Git 仓库工作区 (v0007)
-- git_repos 存 JSON 数组文本, 与 sqlite 同构。
--
-- 注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号。

ALTER TABLE requirements ADD COLUMN IF NOT EXISTS git_repos TEXT NOT NULL DEFAULT '[]';
