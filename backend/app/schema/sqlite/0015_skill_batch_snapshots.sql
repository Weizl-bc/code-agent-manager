-- SQLite 方言: 批次用例快照 (v0015)
-- case_snapshots: 批次启动时的用例快照 JSON ([{case_id,name,params,expected}]),
-- 批次执行与评判均以快照为准, 不受运行中改用例影响, 保证历史可复现.

ALTER TABLE skill_test_batches ADD COLUMN case_snapshots TEXT NOT NULL DEFAULT '[]';
