"""Skill 库单元测试 —— 校验、落盘形态、frontmatter 往返、坏目录容错."""

from __future__ import annotations

import json
import os

import pytest

from app.config.skill_library import (
    DEFAULT_KIND,
    SkillLibrary,
    SkillNotFound,
    render_skill_markdown,
)


@pytest.fixture
def lib(tmp_path) -> SkillLibrary:
    return SkillLibrary(str(tmp_path / "skills"))


# ------------------------------------------------------------------ 校验


class TestValidation:
    @pytest.mark.parametrize("slug", ["a", "demo", "my-skill-2", "a" * 64])
    def test_valid_slugs(self, lib, slug):
        lib.create(slug, "描述", "正文")
        assert lib.get_skill(slug)["slug"] == slug

    @pytest.mark.parametrize(
        "slug",
        [
            "",  # 空
            "Demo",  # 大写
            "1demo",  # 数字开头
            "-demo",  # 中划线开头
            "my_skill",  # 下划线
            "my skill",  # 空格
            "演示",  # 非 ASCII
            "a" * 65,  # 超长
            "../escape",  # 路径穿越
            "nested/slug",  # 含分隔符
            "con",  # Windows 保留设备名
            "LPT1",  # 保留名(大写也已非法)
            None,  # 非字符串
        ],
    )
    def test_invalid_slugs_rejected(self, lib, slug):
        with pytest.raises(ValueError):
            lib.create(slug, "描述", "正文")

    def test_description_must_be_non_empty_and_size_limited(self, lib):
        with pytest.raises(ValueError):
            lib.create("demo", "   ", "正文")
        with pytest.raises(ValueError):
            lib.create("demo", "x" * 1025, "正文")
        # 换行不报错, 而是折成单行 (frontmatter 里就一个标量)
        lib.create("demo", "多行\n描述   折平", "正文")
        assert lib.get_skill("demo")["description"] == "多行 描述 折平"

    def test_body_must_be_non_empty(self, lib):
        with pytest.raises(ValueError):
            lib.create("demo", "描述", "  \n ")
        with pytest.raises(ValueError):
            lib.create("demo", "描述", "x" * 100_001)

    def test_kind_validated(self, lib):
        with pytest.raises(ValueError):
            lib.create("demo", "描述", "正文", kind="prompt")
        lib.create("demo", "描述", "正文", kind="command")
        assert lib.get_skill("demo")["kind"] == "command"
        assert lib.get_skill("demo")["kind"] != DEFAULT_KIND


# ------------------------------------------------------------------ 落盘


class TestPersistence:
    def test_layout_is_dir_per_skill(self, lib):
        lib.create("demo", "演示", "正文")
        target = os.path.join(lib.library_dir, "demo")
        assert os.path.isfile(os.path.join(target, "SKILL.md"))
        assert os.path.isfile(os.path.join(target, "meta.json"))
        # 无常驻临时文件残留 (atomic_write 的 tmp 必须已 rename 掉)
        assert [n for n in os.listdir(target) if n.endswith(".tmp")] == []

    def test_meta_json_carries_kind_and_timestamps(self, lib):
        lib.create("demo", "演示", "正文", kind="command")
        with open(os.path.join(lib.library_dir, "demo", "meta.json"), encoding="utf-8") as f:
            meta = json.load(f)
        assert meta["kind"] == "command"
        assert meta["created_at"] and meta["updated_at"]

    def test_create_twice_rejected(self, lib):
        lib.create("demo", "演示", "正文")
        with pytest.raises(ValueError):
            lib.create("demo", "别的", "别的正文")

    def test_update_keeps_created_at_moves_updated_at(self, lib):
        lib.create("demo", "演示", "正文")
        first = lib.get_skill("demo")
        lib.update("demo", description="改后", body="改后正文", kind="command")
        second = lib.get_skill("demo")
        assert second["description"] == "改后"
        assert second["body"] == "改后正文"
        assert second["kind"] == "command"
        assert second["created_at"] == first["created_at"]
        assert second["updated_at"] >= first["updated_at"]

    def test_update_partial_keeps_other_fields(self, lib):
        lib.create("demo", "演示", "正文", kind="command")
        lib.update("demo", body="只改正文")
        item = lib.get_skill("demo")
        assert (item["description"], item["body"], item["kind"]) == ("演示", "只改正文", "command")

    def test_delete_then_gone(self, lib):
        lib.create("demo", "演示", "正文")
        lib.delete("demo")
        assert lib.list_skills() == []
        with pytest.raises(SkillNotFound):
            lib.get_skill("demo")
        with pytest.raises(SkillNotFound):
            lib.delete("demo")

    def test_missing_slug_raises_skill_not_found(self, lib):
        with pytest.raises(SkillNotFound):
            lib.get_skill("nope")
        with pytest.raises(SkillNotFound):
            lib.update("nope", body="正文")


# ------------------------------------------------------------------ 读取/容错


class TestReadAndResilience:
    def test_list_is_sorted_and_omits_body(self, lib):
        for slug in ("zeta", "alpha", "mid"):
            lib.create(slug, f"{slug} 的描述", "正文")
        items = lib.list_skills()
        assert [i["slug"] for i in items] == ["alpha", "mid", "zeta"]
        assert all("body" not in i for i in items)
        assert items[0]["description"] == "alpha 的描述"

    def test_missing_library_root_lists_empty(self, tmp_path):
        assert SkillLibrary(str(tmp_path / "never-created")).list_skills() == []

    def test_handwritten_dir_without_meta_falls_back_to_defaults(self, lib):
        target = os.path.join(lib.library_dir, "hand-made")
        os.makedirs(target)
        with open(os.path.join(target, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(render_skill_markdown("hand-made", "手写的", "手写正文"))
        item = lib.get_skill("hand-made")
        assert item["kind"] == DEFAULT_KIND
        assert (item["created_at"], item["updated_at"]) == ("", "")
        assert item["description"] == "手写的"

    def test_dir_without_skill_file_is_skipped(self, lib):
        os.makedirs(os.path.join(lib.library_dir, "empty-dir"))
        lib.create("demo", "演示", "正文")
        assert [i["slug"] for i in lib.list_skills()] == ["demo"]

    def test_stray_file_in_library_root_is_ignored(self, lib):
        os.makedirs(lib.library_dir, exist_ok=True)
        with open(os.path.join(lib.library_dir, "notes.txt"), "w", encoding="utf-8") as f:
            f.write("与 skill 无关")
        lib.create("demo", "演示", "正文")
        assert [i["slug"] for i in lib.list_skills()] == ["demo"]

    def test_corrupt_meta_json_falls_back(self, lib):
        lib.create("demo", "演示", "正文")
        with open(os.path.join(lib.library_dir, "demo", "meta.json"), "w", encoding="utf-8") as f:
            f.write("{ 这不是 json")
        item = lib.get_skill("demo")
        assert item["kind"] == DEFAULT_KIND
        assert item["description"] == "演示"


# ------------------------------------------------------------------ frontmatter 往返


class TestFrontmatterRoundTrip:
    @pytest.mark.parametrize(
        "description",
        [
            "普通描述",
            'description: "带引号" 与冒号',
            "含 # 井号 与 ' 单引号",
            "尾随反斜杠 \\",
            "emoji 🎯 与中文混排",
        ],
    )
    def test_description_survives_render_and_parse(self, lib, description):
        lib.create("demo", description, "正文")
        assert lib.get_skill("demo")["description"] == description

    @pytest.mark.parametrize(
        "body",
        [
            "单行正文",
            "第一行\n第二行\n\n第四行",
            "正文里出现 --- 分隔线\n---\n不是 frontmatter",
            "正文含 name: 冒号开头的行\nname: 假 frontmatter",
            "```python\nprint('代码块')\n```",
        ],
    )
    def test_body_survives_render_and_parse(self, lib, body):
        lib.create("demo", "演示", body)
        assert lib.get_skill("demo")["body"] == body.rstrip()

    def test_body_trailing_whitespace_stripped(self, lib):
        lib.create("demo", "演示", "正文\n\n\n   \n")
        assert lib.get_skill("demo")["body"] == "正文"

    def test_render_shape(self):
        text = render_skill_markdown("demo", "演示用", "第一行\n第二行")
        assert text == '---\nname: demo\ndescription: "演示用"\n---\n\n第一行\n第二行\n'