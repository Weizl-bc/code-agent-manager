-- PostgreSQL 方言: 自动压缩窗口 → 上下文窗口 (v0014)
-- 与 sqlite 同构. 注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号.

ALTER TABLE skill_iterations RENAME COLUMN auto_compact_window TO context_window;
ALTER TABLE skill_test_batches RENAME COLUMN auto_compact_window TO context_window;
ALTER TABLE skill_tests RENAME COLUMN auto_compact_window TO context_window;