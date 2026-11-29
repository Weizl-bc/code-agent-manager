-- SQLite 方言: 上下文窗口配置 (v0013)
-- auto_compact_window 注入 CLI 环境变量 CLAUDE_CODE_AUTO_COMPACT_WINDOW (>=100000).
-- 迭代存默认值, 批次存本次生效值(可覆盖), 运行记录留存实际生效值.

ALTER TABLE skill_iterations ADD COLUMN auto_compact_window INTEGER;
ALTER TABLE skill_test_batches ADD COLUMN auto_compact_window INTEGER;
ALTER TABLE skill_tests ADD COLUMN auto_compact_window INTEGER;
