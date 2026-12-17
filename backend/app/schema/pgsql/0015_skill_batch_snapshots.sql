-- PostgreSQL 方言: 批次用例快照 (v0015)
-- 与 sqlite 同构. 注意: PgStore.execute_script 按分号切分逐句执行, 语句内不能出现分号.

ALTER TABLE skill_test_batches ADD COLUMN case_snapshots TEXT NOT NULL DEFAULT '[]';
