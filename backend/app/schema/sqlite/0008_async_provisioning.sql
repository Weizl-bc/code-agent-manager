-- SQLite 方言: 异步创建/准备状态 (v0008)
-- requirements.provisioning: 正在后台克隆需求工作区
-- requirements.provision_error: 后台准备失败原因
-- instances.start_error: 后台克隆/启动实例失败原因
--
-- 不用 IF NOT EXISTS: SQLite 的 ALTER TABLE ADD COLUMN 不支持该子句。

ALTER TABLE requirements ADD COLUMN provisioning INTEGER NOT NULL DEFAULT 0;
ALTER TABLE requirements ADD COLUMN provision_error TEXT;
ALTER TABLE instances ADD COLUMN start_error TEXT;
