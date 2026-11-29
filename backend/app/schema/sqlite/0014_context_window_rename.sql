-- SQLite 方言: 自动压缩窗口 → 上下文窗口 (v0014)
-- 语义修正: 该配置声明实例上下文窗口大小, 同时注入
-- CLAUDE_CODE_MAX_CONTEXT_TOKENS 与 CLAUDE_CODE_AUTO_COMPACT_WINDOW.

ALTER TABLE skill_iterations RENAME COLUMN auto_compact_window TO context_window;
ALTER TABLE skill_test_batches RENAME COLUMN auto_compact_window TO context_window;
ALTER TABLE skill_tests RENAME COLUMN auto_compact_window TO context_window;