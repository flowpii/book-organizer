# -*- coding: utf-8 -*-
import io
import json

from book_organizer.cli import main
from book_organizer.douban import DoubanError
from book_organizer.models import Suggestion

TAGS_HUOZHE = [
    "余华", "人性", "人生", "活着", "中国文学", "社会", "经典", "小说", "当代文学",
    "生活", "中国", "历史", "真性情", "文学", "中国小说", "苦难", "成长",
    "好书，值得一读", "中国当代文学", "中国现当代文学",
]
TAGS_SANTI = [
    "科幻", "刘慈欣", "三体", "科幻小说", "中国科幻", "硬科幻", "中国", "小说",
    "量子物理", "刘大人的经典", "经典", "哲学", "中国文学", "文学", "科普", "人性",
    "2008", "宇宙", "历史", "悬疑",
]

SEARCH = {
    "活着": [Suggestion("4913064", "活着", "余华", "2012", "https://book.douban.com/subject/4913064/")],
    "三体": [Suggestion("2567698", "三体", "刘慈欣", "2008", "https://book.douban.com/subject/2567698/")],
}
TAGS = {"4913064": TAGS_HUOZHE, "2567698": TAGS_SANTI}


class FakeClient:
    def __init__(self, fail_queries=()):
        self.fail_queries = set(fail_queries)
        self.calls = []

    def search(self, query):
        self.calls.append(("search", query))
        if query in self.fail_queries:
            raise DoubanError("模拟网络错误")
        return list(SEARCH.get(query, []))

    def get_tags(self, subject_id):
        self.calls.append(("tags", subject_id))
        return list(TAGS.get(subject_id, []))

    def lookup_isbn(self, isbn):
        return None

    def close(self):
        pass


def write(path, content=b"data"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def make_books(tmp_path):
    write(tmp_path / "活着 - 余华.epub", b"huozhe")
    write(tmp_path / "三体 刘慈欣.azw3", b"santi")
    write(tmp_path / "未知之书.epub", b"unknown")


def run(args, client=None, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    c = client or FakeClient()
    rc = main(
        args,
        client_factory=lambda **kw: c,
        out=out,
        err=err,
        **kwargs
    )
    return rc, out.getvalue(), err.getvalue()


# ---------------------------------------------------------------------- dry-run / 执行
def test_dry_run_does_not_modify_files(tmp_path):
    make_books(tmp_path)
    rc, out, err = run([str(tmp_path), "--dry-run", "--no-cache", "--delay", "0"])
    assert rc == 0
    assert "预览模式" in out
    assert "中国文学" in out and "经典" in out and "小说" in out
    assert "未匹配" in out
    # 根目录文件保持原样，未创建分类目录
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "三体 刘慈欣.azw3", "未知之书.epub", "活着 - 余华.epub"
    ]
    assert err == ""


def test_execute_with_yes(tmp_path):
    make_books(tmp_path)
    rc, out, err = run([str(tmp_path), "--yes", "--no-cache", "--delay", "0"])
    assert rc == 0
    assert not (tmp_path / "活着 - 余华.epub").exists()
    assert not (tmp_path / "三体 刘慈欣.azw3").exists()
    assert (tmp_path / "未知之书.epub").exists()  # 未匹配：默认留在根目录
    for cat in ("中国文学", "经典", "小说"):
        assert (tmp_path / cat / "活着 - 余华.epub").read_bytes() == b"huozhe"
    for cat in ("科幻", "小说", "量子物理"):
        assert (tmp_path / cat / "三体 刘慈欣.azw3").read_bytes() == b"santi"
    assert "已复制" in out  # 多标签分类：复制到多个目录并删除源文件
    assert "汇总" in out


def test_single_category_moves_not_copies(tmp_path):
    make_books(tmp_path)
    rc, out, _ = run([
        str(tmp_path), "--yes", "--no-cache", "--delay", "0", "--max-tags", "1"
    ])
    assert rc == 0
    assert (tmp_path / "中国文学" / "活着 - 余华.epub").exists()
    assert not (tmp_path / "经典").exists()
    assert not (tmp_path / "小说").exists()  # 三体也只取第一个分类“科幻”
    assert (tmp_path / "科幻" / "三体 刘慈欣.azw3").exists()
    assert not (tmp_path / "量子物理").exists()


def test_unmatched_dir(tmp_path):
    make_books(tmp_path)
    rc, out, _ = run([
        str(tmp_path), "--yes", "--no-cache", "--delay", "0", "--unmatched-dir", "未分类"
    ])
    assert rc == 0
    assert (tmp_path / "未分类" / "未知之书.epub").exists()
    assert not (tmp_path / "未知之书.epub").exists()


def test_keep_source(tmp_path):
    make_books(tmp_path)
    rc, _, _ = run([
        str(tmp_path), "--yes", "--no-cache", "--delay", "0", "--keep-source"
    ])
    assert rc == 0
    assert (tmp_path / "活着 - 余华.epub").exists()
    assert (tmp_path / "中国文学" / "活着 - 余华.epub").exists()
    assert (tmp_path / "经典" / "活着 - 余华.epub").exists()


def test_conflict_skip_cli(tmp_path):
    make_books(tmp_path)
    write(tmp_path / "中国文学" / "活着 - 余华.epub", b"different")
    rc, out, _ = run([
        str(tmp_path), "--yes", "--no-cache", "--delay", "0", "--on-conflict", "skip"
    ])
    assert rc == 0
    assert (tmp_path / "活着 - 余华.epub").exists()  # 冲突被跳过，保留源文件
    assert (tmp_path / "中国文学" / "活着 - 余华.epub").read_bytes() == b"different"
    assert not (tmp_path / "经典").exists()
    assert "已跳过" in out


# ---------------------------------------------------------------------- 确认交互
def test_no_yes_in_non_interactive_aborts(tmp_path):
    make_books(tmp_path)
    rc, out, err = run([str(tmp_path), "--no-cache", "--delay", "0"])
    assert rc == 2
    assert "非交互式" in err
    assert (tmp_path / "活着 - 余华.epub").exists()
    assert not (tmp_path / "中国文学").exists()


def test_confirm_declined_leaves_files(tmp_path):
    make_books(tmp_path)
    rc, out, _ = run(
        [str(tmp_path), "--no-cache", "--delay", "0"],
        confirm_func=lambda prompt: False,
    )
    assert rc == 0
    assert "已取消" in out
    assert (tmp_path / "活着 - 余华.epub").exists()
    assert not (tmp_path / "中国文学").exists()


def test_confirm_accepted_executes(tmp_path):
    make_books(tmp_path)
    rc, out, _ = run(
        [str(tmp_path), "--no-cache", "--delay", "0"],
        confirm_func=lambda prompt: True,
    )
    assert rc == 0
    assert (tmp_path / "中国文学" / "活着 - 余华.epub").exists()
    assert not (tmp_path / "活着 - 余华.epub").exists()


# ---------------------------------------------------------------------- JSON / 报告 / 错误
def test_json_dry_run_output_is_pure_json(tmp_path):
    make_books(tmp_path)
    rc, out, _ = run([str(tmp_path), "--dry-run", "--json", "--no-cache", "--delay", "0"])
    assert rc == 0
    report = json.loads(out)
    assert report["dry_run"] is True
    assert report["executed"] is False
    assert report["summary"]["total"] == 3
    assert report["summary"]["classified"] == 2
    assert report["summary"]["unmatched"] == 1
    by_file = {item["file"]: item for item in report["items"]}
    hz = by_file["活着 - 余华.epub"]
    assert hz["status"] == "classified"
    assert hz["categories"] == ["中国文学", "经典", "小说"]
    assert hz["match"]["subject_id"] == "4913064"
    assert {a["action"] for a in hz["actions"]} == {"copy"}
    assert "正在分析" not in out  # 没有进度文本混入


def test_json_without_yes_requires_yes(tmp_path):
    make_books(tmp_path)
    rc, out, _ = run([str(tmp_path), "--json", "--no-cache", "--delay", "0"])
    assert rc == 2
    assert "error" in json.loads(out)
    assert (tmp_path / "活着 - 余华.epub").exists()


def test_json_with_yes_reports_execution(tmp_path):
    make_books(tmp_path)
    rc, out, _ = run([str(tmp_path), "--json", "--yes", "--no-cache", "--delay", "0"])
    assert rc == 0
    report = json.loads(out)
    assert report["executed"] is True
    assert report["summary"]["copied"] == 2
    assert report["summary"]["moved"] == 0
    by_file = {item["file"]: item for item in report["items"]}
    assert by_file["活着 - 余华.epub"]["result"] == "copied"
    assert by_file["未知之书.epub"]["result"] is None


def test_report_file_written(tmp_path):
    make_books(tmp_path)
    report_path = tmp_path / "out" / "report.json"
    rc, _, _ = run([
        str(tmp_path), "--dry-run", "--no-cache", "--delay", "0",
        "--report", str(report_path),
    ])
    assert rc == 0
    data = json.loads(report_path.read_text(encoding="utf-8"))
    assert data["summary"]["total"] == 3


def test_network_error_per_file_does_not_stop_others(tmp_path):
    make_books(tmp_path)
    client = FakeClient(fail_queries={"活着"})
    rc, out, _ = run([str(tmp_path), "--yes", "--no-cache", "--delay", "0"], client=client)
    assert rc == 1
    assert (tmp_path / "活着 - 余华.epub").exists()  # 出错文件保持原样
    assert not (tmp_path / "三体 刘慈欣.azw3").exists()  # 其他文件继续处理
    assert (tmp_path / "科幻" / "三体 刘慈欣.azw3").exists()
    assert "失败: 模拟网络错误" in out


def test_empty_directory(tmp_path):
    rc, out, _ = run([str(tmp_path), "--dry-run", "--no-cache"])
    assert rc == 0
    assert "没有可处理的图书文件" in out


def test_missing_directory_returns_2(tmp_path):
    rc, _, err = run([str(tmp_path / "not-exist"), "--dry-run"])
    assert rc == 2
    assert "目录不存在" in err


def test_invalid_arguments(tmp_path):
    assert run([str(tmp_path), "--max-tags", "-1", "--dry-run"])[0] == 2
    assert run([str(tmp_path), "--min-score", "1.5", "--dry-run"])[0] == 2
    assert run([str(tmp_path), "--delay", "-1", "--dry-run"])[0] == 2
