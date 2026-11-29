-- SQLite 方言: 实例挂载的 skill 集 (v0002)
-- skills 存 JSON 数组文本 (json.dumps(ensure_ascii=False)), 形如 ["code-review","cam-demo"];
-- 空挂载 = '[]'。真源仍是 CAM_CONFIG_DIR/skills/ 下的目录, 这里只存 slug 列表。
--
-- 不用 IF NOT EXISTS: SQLite 的 ALTER TABLE ADD COLUMN 不支持该子句, 幂等由迁移引擎
-- 的版本表保证 (已应用的版本直接跳过, 见 storage/migration.py)。

ALTER TABLE instances ADD COLUMN skills TEXT NOT NULL DEFAULT '[]';