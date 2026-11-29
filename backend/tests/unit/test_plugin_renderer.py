"""插件渲染器单元测试 —— 路径规范化、与库逐字相同、擦除保护、失败不改目录.

渲染器的三条硬约束 (见模块 docstring) 在这里各有一条断言:

1. 返回规范化绝对路径 —— 否则斜杠令牌静默失效 (PoC v5 vs v6);
2. 产物与库内 SKILL.md 逐字相同 —— "改库 + 重启即生效"的凭据;
3. 先校验后擦除 —— 拼错的挂载不许先把实例插件目录清空。
"""

from __future__ import annotations

import json
import os

import pytest

from app.config.skill_library import SkillLibrary, render_skill_markdown
from app.services.plugin_renderer import (
    MARKER_FILE,
    PLUGIN_NAME,
    PluginRenderError,
    compare_mounts,
    plugin_dir,
    render_plugin,
    skill_token,
    slug_of_token,
)


@pytest.fixture
def lib(tmp_path) -> SkillLibrary:
    library = SkillLibrary(str(tmp_path / "skills"))
    library.create("demo-skill", "演示用 skill", "技能正文")
    library.create("demo-command", "演示用命令", "命令正文\n$ARGUMENTS 不会被替换", kind="command")
    return library


@pytest.fixture
def base(tmp_path) -> str:
    return str(tmp_path / "plugins")


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


# ------------------------------------------------------------------ 路径


class TestPluginDir:
    def test_returns_normalized_absolute_path(self, tmp_path, base):
        # base 故意带 `..`: 未规范化的路径下插件能加载但令牌失效 (PoC v6)
        messy = os.path.join(base, "..", "plugins")
        root = plugin_dir(messy, "inst-1")
        assert os.path.isabs(root)
        assert ".." not in root
        assert root == os.path.normpath(os.path.join(base, "inst-1"))

    def test_render_returns_same_path_as_plugin_dir(self, lib, base):
        assert render_plugin("inst-1", ["demo-skill"], lib, base) == plugin_dir(base, "inst-1")

    @pytest.mark.parametrize("bad", ["../up", "a/b", "", "x" * 65, "有中文", None, 7])
    def test_invalid_instance_id_rejected(self, lib, base, bad):
        with pytest.raises(PluginRenderError):
            render_plugin(bad, ["demo-skill"], lib, base)


# ------------------------------------------------------------------ 产物结构


class TestRenderOutput:
    def test_manifest_and_marker(self, lib, base):
        root = render_plugin("inst-1", ["demo-skill"], lib, base)
        manifest = json.loads(_read(os.path.join(root, ".claude-plugin", "plugin.json")))
        assert manifest["name"] == PLUGIN_NAME  # 令牌前缀 cam-managed:<slug> 的来源
        assert manifest["version"]
        marker = json.loads(_read(os.path.join(root, MARKER_FILE)))
        assert marker["instance_id"] == "inst-1"
        assert marker["plugin_name"] == PLUGIN_NAME
        assert marker["rendered_at"]
        assert marker["skills"] == [
            {"slug": "demo-skill", "kind": "skill", "path": os.path.join("skills", "demo-skill", "SKILL.md")}
        ]

    def test_kind_decides_landing_path(self, lib, base):
        root = render_plugin("inst-1", ["demo-skill", "demo-command"], lib, base)
        assert os.path.isfile(os.path.join(root, "skills", "demo-skill", "SKILL.md"))
        assert os.path.isfile(os.path.join(root, "commands", "demo-command.md"))
        # 两类落点不交叉: command 不落 skills/, skill 不落 commands/
        assert not os.path.exists(os.path.join(root, "skills", "demo-command"))
        assert not os.path.exists(os.path.join(root, "commands", "demo-skill.md"))

    def test_rendered_bytes_identical_to_library(self, lib, base):
        """不变量: 渲染产物 == 库内容的同一渲染函数输出 (不追加任何东西)."""
        root = render_plugin("inst-1", ["demo-skill", "demo-command"], lib, base)
        for slug, rel in (
            ("demo-skill", os.path.join("skills", "demo-skill", "SKILL.md")),
            ("demo-command", os.path.join("commands", "demo-command.md")),
        ):
            skill = lib.get_skill(slug)
            assert _read(os.path.join(root, rel)) == _read(
                os.path.join(lib.library_dir, slug, "SKILL.md")
            )
            assert _read(os.path.join(root, rel)) == render_skill_markdown(
                slug, skill["description"], skill["body"]
            )

    def test_empty_mount_still_yields_valid_plugin_dir(self, lib, base):
        root = render_plugin("inst-1", [], lib, base)
        assert os.path.isfile(os.path.join(root, ".claude-plugin", "plugin.json"))
        assert os.path.isfile(os.path.join(root, MARKER_FILE))
        assert json.loads(_read(os.path.join(root, MARKER_FILE)))["skills"] == []

    def test_duplicate_slugs_deduped(self, lib, base):
        root = render_plugin("inst-1", ["demo-skill", "demo-skill"], lib, base)
        assert json.loads(_read(os.path.join(root, MARKER_FILE)))["skills"] == [
            {"slug": "demo-skill", "kind": "skill", "path": os.path.join("skills", "demo-skill", "SKILL.md")}
        ]

    def test_rerender_drops_ghost_skill(self, lib, base):
        render_plugin("inst-1", ["demo-skill", "demo-command"], lib, base)
        root = render_plugin("inst-1", ["demo-command"], lib, base)
        assert not os.path.exists(os.path.join(root, "skills", "demo-skill"))
        assert os.path.isfile(os.path.join(root, "commands", "demo-command.md"))

    def test_instances_are_isolated(self, lib, base):
        a = render_plugin("inst-a", ["demo-skill"], lib, base)
        b = render_plugin("inst-b", ["demo-command"], lib, base)
        assert a != b
        assert not os.path.exists(os.path.join(b, "skills"))

    def test_library_edit_takes_effect_on_rerender(self, lib, base):
        render_plugin("inst-1", ["demo-skill"], lib, base)
        lib.update("demo-skill", body="改后的正文")
        root = render_plugin("inst-1", ["demo-skill"], lib, base)
        assert "改后的正文" in _read(os.path.join(root, "skills", "demo-skill", "SKILL.md"))


# ------------------------------------------------------------------ 失败与保护


class TestWipeProtection:
    def test_unknown_slug_leaves_target_untouched(self, lib, base):
        """约束 3: 一个拼错的 slug 不许把实例已有的插件目录清空."""
        root = render_plugin("inst-1", ["demo-skill"], lib, base)
        before = _read(os.path.join(root, "skills", "demo-skill", "SKILL.md"))
        # 库层 SkillNotFound 在渲染边界翻译成 PluginRenderError: 调用方只认一种失败
        with pytest.raises(PluginRenderError):
            render_plugin("inst-1", ["demo-skill", "typo-slug"], lib, base)
        assert _read(os.path.join(root, "skills", "demo-skill", "SKILL.md")) == before
        assert os.path.isfile(os.path.join(root, MARKER_FILE))

    def test_unmarked_non_empty_dir_refused(self, lib, base):
        root = plugin_dir(base, "inst-1")
        os.makedirs(root)
        with open(os.path.join(root, "用户手放的文件.txt"), "w", encoding="utf-8") as f:
            f.write("不是本系统生成的")
        with pytest.raises(PluginRenderError):
            render_plugin("inst-1", ["demo-skill"], lib, base)
        assert os.path.isfile(os.path.join(root, "用户手放的文件.txt"))

    def test_marked_dir_is_replaced(self, lib, base):
        root = render_plugin("inst-1", ["demo-skill"], lib, base)
        with open(os.path.join(root, "上次遗留.txt"), "w", encoding="utf-8") as f:
            f.write("幽灵文件")
        render_plugin("inst-1", ["demo-skill"], lib, base)
        assert not os.path.exists(os.path.join(root, "上次遗留.txt"))

    def test_target_is_a_file_refused(self, lib, base):
        os.makedirs(base, exist_ok=True)
        with open(plugin_dir(base, "inst-1"), "w", encoding="utf-8") as f:
            f.write("占位")
        with pytest.raises(PluginRenderError):
            render_plugin("inst-1", ["demo-skill"], lib, base)

    def test_empty_marked_dir_is_replaced(self, lib, base):
        root = plugin_dir(base, "inst-1")
        os.makedirs(root)  # 空目录没有标记也允许 (没有可丢失的内容)
        assert render_plugin("inst-1", ["demo-skill"], lib, base) == root
        assert os.path.isfile(os.path.join(root, "skills", "demo-skill", "SKILL.md"))

    def test_unsupported_kind_rejected(self, base):
        """库里将来新增 kind 而渲染器不认识时, 宁可报错也不静默少落一个文件.

        真实库路径到不了这里 (未知 kind 被 SkillLibrary._read 兜成默认值), 所以用桩
        直接把异常 kind 喂给渲染器 —— 守的是"库先走一步"这个将来时。
        """

        class FutureLibrary:
            @staticmethod
            def get_skill(slug):
                return {"slug": slug, "description": "描述", "body": "正文", "kind": "prompt"}

        with pytest.raises(PluginRenderError):
            render_plugin("inst-1", ["weird"], FutureLibrary(), base)

# ------------------------------------------------------- 挂载意图 vs init 实报


class TestTokenNamespace:
    def test_roundtrip(self):
        assert slug_of_token(skill_token("demo-skill")) == "demo-skill"

    def test_foreign_tokens_not_ours(self):
        """别人的插件/内置 skill 出现在清单里不是本功能的异常 —— 一律不认."""
        for token in ["superpowers:brainstorm", "cam-managed", "", "其他:demo-skill"]:
            assert slug_of_token(token) is None

    def test_non_string_is_none(self):
        assert slug_of_token(None) is None
        assert slug_of_token(7) is None


class TestCompareMounts:
    def test_unknown_facts_return_none(self):
        """还没 init → None, 而不是把"还不知道"渲染成"挂载未生效"."""
        assert compare_mounts(["demo-skill"], None) is None

    def test_all_mounted_and_reported(self):
        result = compare_mounts(["demo-skill"], ["cam-managed:demo-skill"])
        assert result == {"ok": True, "missing": [], "extra": []}

    def test_missing_slug_is_flagged(self):
        """挂了两个只生效一个 —— 这条是用户最该看见的坏."""
        result = compare_mounts(
            ["demo-skill", "demo-command"], ["cam-managed:demo-skill"]
        )
        assert result["ok"] is False
        assert result["missing"] == ["demo-command"]
        assert result["extra"] == []

    def test_extra_slug_is_flagged(self):
        """没挂却出现: 上次运行的残留目录被 CLI 读到."""
        result = compare_mounts(["demo-skill"], ["cam-managed:demo-skill", "cam-managed:残留"])
        assert result["ok"] is False
        assert result["extra"] == ["残留"]
        assert result["missing"] == []

    def test_foreign_tokens_do_not_count_as_extra(self):
        """别人的插件不在挂载集管辖范围 —— 不该被报成残留."""
        result = compare_mounts(["demo-skill"], ["cam-managed:demo-skill", "superpowers:brainstorm"])
        assert result == {"ok": True, "missing": [], "extra": []}

    def test_empty_mount_with_facts_is_ok(self):
        assert compare_mounts([], []) == {"ok": True, "missing": [], "extra": []}

    def test_order_follows_each_side(self):
        """两侧各自按出现顺序, 前端可原样展示."""
        result = compare_mounts(["b", "a"], ["cam-managed:a"])
        assert result["missing"] == ["b"]
        assert result["extra"] == []

    def test_invalid_and_none_mounts_tolerated(self):
        assert compare_mounts(None, None) is None
        assert compare_mounts(None, []) == {"ok": True, "missing": [], "extra": []}
