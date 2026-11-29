-- SQLite 方言: Skill 版本文件清单 (v0012)
-- 技能包附加文件 (scripts/reference 等) 内容存磁盘 DATA_DIR/skill-packages/<version_id>/<path>,
-- 本表只存清单 (路径/大小/编码)。SKILL.md 正文仍在 skill_versions.skill_text。

CREATE TABLE IF NOT EXISTS skill_version_files (
    id          TEXT PRIMARY KEY,
    version_id  TEXT NOT NULL,
    path        TEXT NOT NULL,
    size        INTEGER NOT NULL DEFAULT 0,
    encoding    TEXT NOT NULL DEFAULT 'text',
    created_at  TEXT NOT NULL,
    UNIQUE (version_id, path)
);
CREATE INDEX IF NOT EXISTS idx_skill_version_files_version ON skill_version_files(version_id);