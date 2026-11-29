-- PostgreSQL 方言: 实例挂载的 skill 集 (v0002)
-- skills 存 JSON 数组文本 (json.dumps(ensure_ascii=False)), 形如 ["code-review","cam-demo"];
-- 空挂载 = '[]'。真源仍是 CAM_CONFIG_DIR/skills/ 下的目录, 这里只存 slug 列表。
--
-- 注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号。

ALTER TABLE instances ADD COLUMN IF NOT EXISTS skills TEXT NOT NULL DEFAULT '[]';