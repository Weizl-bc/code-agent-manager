-- SQLite 方言: 需求的多 Git 仓库工作区 (v0007)
-- git_repos 存 JSON 数组文本: [{"url","branch","name","path"}]。
-- workspace_path 仍是编排实例 cwd (需求工作区根), 每个仓库克隆在其独立子目录。
--
-- 不用 IF NOT EXISTS: SQLite 的 ALTER TABLE ADD COLUMN 不支持该子句, 幂等由迁移引擎
-- 的版本表保证 (已应用的版本直接跳过, 见 storage/migration.py)。

ALTER TABLE requirements ADD COLUMN git_repos TEXT NOT NULL DEFAULT '[]';
