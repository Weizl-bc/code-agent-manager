-- PostgreSQL 方言: 上下文窗口配置 (v0013)
-- 与 sqlite 同构. 注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号.

ALTER TABLE skill_iterations ADD COLUMN auto_compact_window INTEGER;
ALTER TABLE skill_test_batches ADD COLUMN auto_compact_window INTEGER;
ALTER TABLE skill_tests ADD COLUMN auto_compact_window INTEGER;
