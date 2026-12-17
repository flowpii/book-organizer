# -*- coding: utf-8 -*-
import pytest

from book_organizer.organizer import (
    Organizer,
    parse_extensions,
    sanitize_categories,
    sanitize_dirname,
    scan_books,
)


def write(path, content=b"data"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


# ---------------------------------------------------------------------- 基本移动/复制
def test_single_category_moves_file(tmp_path):
    source = write(tmp_path / "活着 - 余华.epub", b"book")
    org = Organizer(tmp_path)
    plan = org.make_plan(source, ["中国文学"])
    assert plan.feasible and plan.mode == "move"
    result = org.execute(plan)
    assert result.status == "moved"
    assert result.removed_source is True
    assert not source.exists()
    dest = tmp_path / "中国文学" / "活着 - 余华.epub"
    assert dest.read_bytes() == b"book"
    assert result.actions == [{
        "category": "中国文学",
        "dest": "中国文学/活着 - 余华.epub",
        "action": "move",
    }]


def test_multiple_categories_copy_then_remove_source(tmp_path):
    source = write(tmp_path / "活着 - 余华.epub", b"book")
    org = Organizer(tmp_path)
    plan = org.make_plan(source, ["中国文学", "经典", "小说"])
    assert plan.mode == "copy"
    result = org.execute(plan)
    assert result.status == "copied"
    assert result.removed_source is True
    assert not source.exists()
    for cat in ("中国文学", "经典", "小说"):
        assert (tmp_path / cat / source.name).read_bytes() == b"book"
    assert len(result.actions) == 3
    assert all(a["action"] == "copy" for a in result.actions)


def test_keep_source_multi(tmp_path):
    source = write(tmp_path / "三体.epub", b"book")
    org = Organizer(tmp_path, keep_source=True)
    plan = org.make_plan(source, ["科幻", "小说"])
    assert plan.mode == "copy"
    result = org.execute(plan)
    assert result.status == "copied"
    assert result.removed_source is False
    assert source.exists()
    assert (tmp_path / "科幻" / "三体.epub").exists()
    assert (tmp_path / "小说" / "三体.epub").exists()


def test_keep_source_single_copies(tmp_path):
    source = write(tmp_path / "三体.epub", b"book")
    org = Organizer(tmp_path, keep_source=True)
    plan = org.make_plan(source, ["科幻"])
    assert plan.mode == "copy"
    result = org.execute(plan)
    assert result.status == "copied"
    assert source.exists()
    assert (tmp_path / "科幻" / "三体.epub").exists()


def test_plan_is_read_only(tmp_path):
    source = write(tmp_path / "活着.epub", b"book")
    org = Organizer(tmp_path)
    plan = org.make_plan(source, ["中国文学", "经典"])
    assert plan.mode == "copy"
    # make_plan 不应创建任何目录或修改文件
    assert source.exists()
    assert not (tmp_path / "中国文学").exists()
    assert not (tmp_path / "经典").exists()


# ---------------------------------------------------------------------- 冲突处理
def test_conflict_same_content_single_dedupes(tmp_path):
    source = write(tmp_path / "活着.epub", b"same")
    existing = write(tmp_path / "中国文学" / "活着.epub", b"same")
    org = Organizer(tmp_path, on_conflict="rename")
    plan = org.make_plan(source, ["中国文学"])
    assert plan.mode == "dedupe"
    assert plan.targets[0].mode == "identical"
    result = org.execute(plan)
    assert result.status == "deduplicated"
    assert not source.exists()
    assert existing.read_bytes() == b"same"


def test_conflict_same_content_multi_reuses_existing_copy(tmp_path):
    source = write(tmp_path / "活着.epub", b"same")
    existing = write(tmp_path / "中国文学" / "活着.epub", b"same")
    org = Organizer(tmp_path)
    plan = org.make_plan(source, ["中国文学", "经典"])
    assert plan.mode == "copy"
    modes = {t.category: t.mode for t in plan.targets}
    assert modes == {"中国文学": "identical", "经典": "new"}
    result = org.execute(plan)
    assert result.status == "copied"
    assert not source.exists()
    assert existing.read_bytes() == b"same"
    assert (tmp_path / "经典" / "活着.epub").read_bytes() == b"same"
    assert not (tmp_path / "中国文学" / "活着 (1).epub").exists()


def test_conflict_different_content_rename(tmp_path):
    source = write(tmp_path / "活着.epub", b"new")
    existing = write(tmp_path / "中国文学" / "活着.epub", b"old")
    org = Organizer(tmp_path)
    plan = org.make_plan(source, ["中国文学"])
    assert plan.mode == "move"
    assert plan.targets[0].mode == "rename"
    result = org.execute(plan)
    assert result.status == "moved"
    assert not source.exists()
    assert existing.read_bytes() == b"old"
    assert (tmp_path / "中国文学" / "活着 (1).epub").read_bytes() == b"new"


def test_conflict_rename_skips_existing_suffix(tmp_path):
    source = write(tmp_path / "活着.epub", b"third")
    write(tmp_path / "中国文学" / "活着.epub", b"first")
    write(tmp_path / "中国文学" / "活着 (1).epub", b"second")
    org = Organizer(tmp_path)
    plan = org.make_plan(source, ["中国文学"])
    result = org.execute(plan)
    assert result.status == "moved"
    assert (tmp_path / "中国文学" / "活着 (2).epub").read_bytes() == b"third"


def test_conflict_rename_multi(tmp_path):
    source = write(tmp_path / "活着.epub", b"new")
    existing = write(tmp_path / "中国文学" / "活着.epub", b"old")
    org = Organizer(tmp_path)
    plan = org.make_plan(source, ["中国文学", "经典"])
    assert {t.category: t.mode for t in plan.targets} == {"中国文学": "rename", "经典": "new"}
    result = org.execute(plan)
    assert result.status == "copied"
    assert not source.exists()
    assert existing.read_bytes() == b"old"
    assert (tmp_path / "中国文学" / "活着 (1).epub").read_bytes() == b"new"
    assert (tmp_path / "经典" / "活着.epub").read_bytes() == b"new"


def test_conflict_skip_single(tmp_path):
    source = write(tmp_path / "活着.epub", b"new")
    existing = write(tmp_path / "中国文学" / "活着.epub", b"old")
    org = Organizer(tmp_path, on_conflict="skip")
    plan = org.make_plan(source, ["中国文学"])
    assert not plan.feasible and plan.mode == "skip"
    result = org.execute(plan)
    assert result.status == "skipped"
    assert source.exists()
    assert existing.read_bytes() == b"old"


def test_conflict_skip_multi_is_all_or_nothing(tmp_path):
    source = write(tmp_path / "活着.epub", b"new")
    existing = write(tmp_path / "中国文学" / "活着.epub", b"old")
    org = Organizer(tmp_path, on_conflict="skip")
    plan = org.make_plan(source, ["中国文学", "经典"])
    assert not plan.feasible
    result = org.execute(plan)
    assert result.status == "skipped"
    assert source.exists()
    assert existing.read_bytes() == b"old"
    # 不能只复制到“经典”而留下半成品
    assert not (tmp_path / "经典").exists()


def test_conflict_overwrite_single(tmp_path):
    source = write(tmp_path / "活着.epub", b"new")
    existing = write(tmp_path / "中国文学" / "活着.epub", b"old")
    org = Organizer(tmp_path, on_conflict="overwrite")
    plan = org.make_plan(source, ["中国文学"])
    assert plan.targets[0].mode == "overwrite"
    result = org.execute(plan)
    assert result.status == "moved"
    assert not source.exists()
    assert existing.read_bytes() == b"new"


def test_conflict_overwrite_multi(tmp_path):
    source = write(tmp_path / "活着.epub", b"new")
    existing = write(tmp_path / "中国文学" / "活着.epub", b"old")
    org = Organizer(tmp_path, on_conflict="overwrite", keep_source=True)
    plan = org.make_plan(source, ["中国文学", "经典"])
    assert {t.category: t.mode for t in plan.targets} == {"中国文学": "overwrite", "经典": "new"}
    result = org.execute(plan)
    assert result.status == "copied"
    assert existing.read_bytes() == b"new"
    assert (tmp_path / "经典" / "活着.epub").read_bytes() == b"new"
    assert source.exists()


# ---------------------------------------------------------------------- 失败回滚
def test_copy_failure_rolls_back_and_keeps_source(tmp_path, monkeypatch):
    source = write(tmp_path / "活着.epub", b"book")
    org = Organizer(tmp_path)
    plan = org.make_plan(source, ["中国文学", "经典", "小说"])

    original = Organizer._copy_atomic
    calls = {"n": 0}

    def flaky(src, dest, overwrite):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk full")
        return original(src, dest, overwrite)

    monkeypatch.setattr(Organizer, "_copy_atomic", staticmethod(flaky))
    result = org.execute(plan)
    assert result.status == "error"
    assert source.exists()
    assert (tmp_path / "中国文学" / "活着.epub").exists() is False
    assert (tmp_path / "经典" / "活着.epub").exists() is False
    assert (tmp_path / "小说" / "活着.epub").exists() is False
    # 没有残留临时文件
    for p in tmp_path.rglob("*.tmp"):
        raise AssertionError("leftover tmp file: %s" % p)


def test_execute_missing_source_returns_error(tmp_path):
    org = Organizer(tmp_path)
    from book_organizer.models import BookPlan
    plan = BookPlan(source=tmp_path / "gone.epub", categories=["文学"])
    result = org.execute(plan)
    assert result.status == "error"
    assert not (tmp_path / "文学").exists()


# ---------------------------------------------------------------------- 目录名清理/扫描
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("中国文学", "中国文学"),
        ("C++/编程", "C++_编程"),
        ('a:b*c?d"e<f>g|h', "a_b_c_d_e_f_g_h"),
        ("  小说  ", "小说"),
        ("foo. ", "foo"),
        ("..", ""),
        ("", ""),
        ("   ", ""),
        ("CON", "_CON"),
        ("com1", "_com1"),
        ("a" * 100, "a" * 80),
    ],
)
def test_sanitize_dirname(raw, expected):
    assert sanitize_dirname(raw) == expected


def test_sanitize_categories_dedupes_after_cleaning():
    assert sanitize_categories(["a/b", "a_b", "a_b", "", "小说", "小说"]) == ["a_b", "小说"]


def test_scan_books_filters_and_ignores_subdirectories(tmp_path):
    write(tmp_path / "b.PDF", b"1")
    write(tmp_path / "a.epub", b"2")
    write(tmp_path / "note.txt", b"3")
    write(tmp_path / ".hidden.epub", b"4")
    write(tmp_path / "Thumbs.db", b"5")
    write(tmp_path / "小说" / "c.epub", b"6")  # 已有分类目录内的文件不处理
    (tmp_path / "empty_dir").mkdir()
    names = [p.name for p in scan_books(tmp_path, "epub,pdf")]
    assert names == ["a.epub", "b.PDF"]


def test_parse_extensions():
    assert parse_extensions("epub, .PDF,,mobi") == {".epub", ".pdf", ".mobi"}
    assert parse_extensions(["epub", ".txt"]) == {".epub", ".txt"}
