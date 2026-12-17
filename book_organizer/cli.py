# -*- coding: utf-8 -*-
"""命令行入口：扫描 → 豆瓣匹配 → 规划 → 确认 → 移动/复制 → 报告。"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from . import __version__
from .cache import JsonCache
from .classifier import Classifier
from .douban import DoubanClient, DoubanError
from .filename_parser import SUPPORTED_EXTENSIONS, parse_filename
from .models import BookPlan, Classification, ExecutionResult, ParsedName
from .organizer import (
    CONFLICT_POLICIES,
    Organizer,
    OrganizerError,
    _rel,
    parse_extensions,
    sanitize_dirname,
    scan_books,
)

DEFAULT_EXTENSIONS = "epub,mobi,azw3,azw,pdf,txt,djvu,chm,fb2,cbz,cbr,doc,docx,rtf,html,htm"


@dataclass
class Item:
    path: Path
    parsed: ParsedName
    classification: Classification
    plan: Optional[BookPlan] = None
    execution: Optional[ExecutionResult] = None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="book-organizer",
        description="根据豆瓣网标签自动分类本地目录中的电子书：在根目录下创建分类目录，"
                    "单分类移动、多标签分类复制到每个类别目录。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python -m book_organizer D:\\Books --dry-run\n"
            "  python -m book_organizer D:\\Books --yes\n"
            "  python -m book_organizer D:\\Books --max-tags 2 --unmatched-dir 未分类 --yes\n"
        ),
    )
    parser.add_argument("directory", help="包含图书文件的根目录")
    parser.add_argument("-n", "--dry-run", action="store_true",
                        help="只预览分类与操作计划，不修改任何文件")
    parser.add_argument("-y", "--yes", action="store_true",
                        help="跳过确认提示，直接执行")
    parser.add_argument("--max-tags", type=int, default=3, metavar="N",
                        help="每本书最多使用的标签数，0 表示不限制（默认 3）")
    parser.add_argument("--strategy", choices=("smart", "top"), default="smart",
                        help="标签选择策略：smart 优先像分类的标签；top 按豆瓣标签顺序取前 N 个（默认 smart）")
    parser.add_argument("--extensions", default=DEFAULT_EXTENSIONS,
                        help="要处理的文件扩展名，逗号分隔（默认: %(default)s）")
    parser.add_argument("--unmatched-dir", default=None, metavar="NAME",
                        help="把未匹配/无可用标签的图书移动到该目录（默认留在根目录）")
    parser.add_argument("--keep-source", action="store_true",
                        help="复制到分类目录后保留源文件（默认单分类移动，多分类复制后删除源文件）")
    parser.add_argument("--on-conflict", choices=CONFLICT_POLICIES, default="rename",
                        help="目标目录已存在同名文件时的策略（默认 rename：自动重命名）")
    parser.add_argument("--min-score", type=float, default=0.72, metavar="0-1",
                        help="豆瓣候选图书的最低匹配置信度（默认 0.72）")
    parser.add_argument("--delay", type=float, default=1.5, metavar="SEC",
                        help="豆瓣请求之间的最小间隔秒数（默认 1.5）")
    parser.add_argument("--timeout", type=float, default=15.0, metavar="SEC",
                        help="单次 HTTP 请求超时秒数（默认 15）")
    parser.add_argument("--retries", type=int, default=3, metavar="N",
                        help="网络错误或限流时的重试次数（默认 3）")
    parser.add_argument("--refresh", action="store_true",
                        help="忽略本地缓存，重新请求豆瓣")
    parser.add_argument("--no-cache", action="store_true",
                        help="不读取也不写入本地缓存")
    parser.add_argument("--cache-file", default=None, metavar="PATH",
                        help="指定缓存文件路径（默认位于用户缓存目录）")
    parser.add_argument("--report", default=None, metavar="PATH",
                        help="把 JSON 格式的完整报告写入指定文件")
    parser.add_argument("--json", action="store_true",
                        help="以 JSON 格式把最终报告输出到 stdout（不打印进度）")
    parser.add_argument("--version", action="version", version="book-organizer %s" % __version__)
    return parser


def _default_confirm(prompt: str, out: Any) -> Optional[bool]:
    """返回 True/False；非交互式终端返回 None。"""
    try:
        is_tty = sys.stdin.isatty()
    except Exception:
        is_tty = False
    if not is_tty:
        return None
    out.write(prompt)
    out.flush()
    try:
        line = sys.stdin.readline()
    except Exception:
        return None
    return line.strip().lower() in ("y", "yes", "是")


def _plan_action_records(root: Path, plan: Optional[BookPlan]) -> List[Dict[str, str]]:
    if plan is None or not plan.feasible:
        return []
    return [
        {"category": t.category, "dest": _rel(root, t.dest), "action": t.action}
        for t in plan.targets
    ]


def _record_for_item(root: Path, item: Item) -> Dict[str, Any]:
    c = item.classification
    rec = {
        "file": item.path.name,
        "status": c.status,
        "parsed": {
            "title": item.parsed.title,
            "author": item.parsed.author,
            "isbn": item.parsed.isbn,
        },
        "match": None,
        "tags": list(c.tags),
        "categories": list(item.plan.categories) if item.plan else [],
        "fallback": bool(item.plan.fallback) if item.plan else False,
        "mode": item.plan.mode if (item.plan and item.plan.feasible) else None,
        "actions": [],
        "result": None,
        "plan_reason": None,
        "message": c.message,
        "error": c.error,
    }
    if c.match is not None:
        s = c.match.suggestion
        rec["match"] = {
            "subject_id": s.subject_id,
            "title": s.title,
            "author": s.author,
            "year": s.year,
            "url": s.url,
            "score": round(c.match.score, 4),
            "title_score": round(c.match.title_score, 4),
            "author_score": (
                round(c.match.author_score, 4) if c.match.author_score is not None else None
            ),
            "query": c.match.query,
        }
    if item.execution is not None:
        rec["result"] = item.execution.status
        rec["actions"] = item.execution.actions
        if item.execution.message:
            rec["message"] = item.execution.message
    else:
        rec["actions"] = _plan_action_records(root, item.plan)
        if item.plan is not None and not item.plan.feasible:
            rec["plan_reason"] = item.plan.reason
    return rec


def _build_report(
    root: Path,
    items: Sequence[Item],
    dry_run: bool,
    executed: bool,
    extra_error: Optional[str] = None,
) -> Dict[str, Any]:
    records = [_record_for_item(root, it) for it in items]
    summary = {
        "total": len(items),
        "classified": sum(1 for it in items if it.classification.status == "classified"),
        "unmatched": sum(
            1 for it in items if it.classification.status in ("unmatched", "untagged")
        ),
        "errors": sum(
            1
            for it in items
            if it.classification.status == "error"
            or (it.execution is not None and it.execution.status == "error")
        ),
        "moved": sum(
            1 for it in items
            if it.execution is not None and it.execution.status == "moved"
        ),
        "copied": sum(
            1 for it in items
            if it.execution is not None and it.execution.status == "copied"
        ),
        "deduplicated": sum(
            1 for it in items
            if it.execution is not None and it.execution.status == "deduplicated"
        ),
        "skipped": sum(
            1
            for it in items
            if (it.execution is not None and it.execution.status == "skipped")
            or (it.plan is not None and not it.plan.feasible)
        ),
    }
    report = {
        "directory": str(root),
        "dry_run": bool(dry_run),
        "executed": bool(executed),
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "summary": summary,
        "items": records,
    }
    if extra_error:
        report["error"] = extra_error
    return report


def _emit_report_file(report: Dict[str, Any], path: str, err: Any) -> None:
    try:
        report_path = Path(path).expanduser()
        if report_path.parent and str(report_path.parent) not in ("", "."):
            report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        err.write("警告: 无法写入报告文件 %s: %s\n" % (path, exc))


def _print_plan(items: Sequence[Item], root: Path, keep_source: bool, out: Any) -> None:
    out.write("\n执行计划:\n")
    for idx, item in enumerate(items, 1):
        c = item.classification
        plan = item.plan
        out.write("  %d. %s\n" % (idx, item.path.name))
        if c.match is not None:
            s = c.match.suggestion
            who = (" / " + s.author) if s.author else ""
            title = s.title or item.parsed.title or s.subject_id
            out.write("     匹配: 《%s》%s  (ID %s, 置信度 %.2f)\n" % (
                title, who, s.subject_id, c.match.score))
        if c.tags:
            out.write("     豆瓣标签: %s\n" % " / ".join(c.tags))
        if plan is not None and plan.feasible:
            if plan.fallback:
                out.write("     分类: %s（未匹配到豆瓣分类，归入未分类目录）\n" % " / ".join(plan.categories))
            else:
                out.write("     分类: %s\n" % " / ".join(plan.categories))
            for t in plan.targets:
                rel = _rel(root, t.dest)
                if t.action == "remove_source":
                    out.write("     - 已存在相同文件: %s（将删除源文件）\n" % rel)
                elif t.action == "exists":
                    out.write("     - 已存在相同文件: %s\n" % rel)
                elif t.action == "move":
                    out.write("     - 移动 → %s\n" % rel)
                elif t.action == "copy":
                    out.write("     - 复制 → %s\n" % rel)
            if plan.mode == "copy":
                if keep_source:
                    out.write("     （保留源文件）\n")
                else:
                    out.write("     （复制完成后删除源文件）\n")
            elif plan.mode == "dedupe":
                if keep_source:
                    out.write("     （保留源文件）\n")
                elif len(plan.targets) > 1:
                    out.write("     （各目标目录已有相同文件，将删除源文件）\n")
        else:
            if plan is not None and not plan.feasible:
                out.write("     状态: 跳过 — %s\n" % plan.reason)
            elif c.status == "error":
                out.write("     状态: 失败 — %s\n" % (c.error or c.message))
            else:
                out.write("     状态: 未匹配 — %s\n" % c.message)
            out.write("     处理: 文件保留在根目录\n")


def _make_output_safe(stream: Any) -> None:
    """Windows 控制台/重定向编码可能无法表示书名里的特殊字符（如 •），避免直接崩溃。"""
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(errors="replace")
        except Exception:
            pass


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    client_factory: Optional[Callable[..., Any]] = None,
    confirm_func: Optional[Callable[[str], bool]] = None,
    out: Any = None,
    err: Any = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    out = out or sys.stdout
    err = err or sys.stderr
    _make_output_safe(out)
    _make_output_safe(err)

    # ---------------------------------------------------------------- 参数校验
    if args.max_tags < 0:
        err.write("参数错误: --max-tags 不能为负数\n")
        return 2
    if not (0.0 <= args.min_score <= 1.0):
        err.write("参数错误: --min-score 必须在 0 到 1 之间\n")
        return 2
    if args.delay < 0:
        err.write("参数错误: --delay 不能为负数\n")
        return 2
    if args.timeout <= 0:
        err.write("参数错误: --timeout 必须大于 0\n")
        return 2
    if args.retries < 0:
        err.write("参数错误: --retries 不能为负数\n")
        return 2
    extensions = parse_extensions(args.extensions)
    if not extensions:
        err.write("参数错误: --extensions 不能为空\n")
        return 2
    if args.unmatched_dir is not None and not sanitize_dirname(args.unmatched_dir):
        err.write("参数错误: --unmatched-dir 不是合法的目录名\n")
        return 2

    root = Path(args.directory).expanduser()
    if not root.exists() or not root.is_dir():
        err.write("错误: 目录不存在或不是目录: %s\n" % root)
        return 2
    root = root.resolve()

    if args.json and not args.dry_run and not args.yes:
        payload = {"error": "使用 --json 且非 --dry-run 时必须同时指定 --yes"}
        out.write(json.dumps(payload, ensure_ascii=False) + "\n")
        return 2

    quiet = bool(args.json)

    # ---------------------------------------------------------------- 扫描文件
    try:
        files = scan_books(root, extensions)
    except OrganizerError as exc:
        err.write("错误: %s\n" % exc)
        return 2
    if not files:
        report = _build_report(root, [], args.dry_run, executed=False)
        if args.report:
            _emit_report_file(report, args.report, err)
        if args.json:
            out.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        else:
            out.write("目录中没有可处理的图书文件: %s\n" % root)
        return 0

    # ---------------------------------------------------------------- 匹配分类
    organizer = Organizer(
        root, keep_source=args.keep_source, on_conflict=args.on_conflict
    )
    cache = None if args.no_cache else JsonCache(args.cache_file)
    if client_factory is None:
        client_factory = DoubanClient
    client = None
    items = []  # type: List[Item]
    try:
        client = client_factory(
            cache=cache,
            delay=args.delay,
            timeout=args.timeout,
            retries=args.retries,
            refresh=args.refresh,
        )
        classifier = Classifier(
            client,
            max_tags=args.max_tags,
            strategy=args.strategy,
            min_score=args.min_score,
        )
        total = len(files)
        if not quiet:
            out.write("正在分析 %d 个图书文件...\n" % total)
            out.flush()

        for idx, path in enumerate(files, 1):
            parsed = parse_filename(path.name)
            try:
                classification = classifier.classify(parsed)
            except DoubanError as exc:
                classification = Classification(
                    parsed=parsed, status="error", error=str(exc), message=str(exc)
                )
            except Exception as exc:  # 单个文件失败不影响其他文件
                msg = "%s: %s" % (type(exc).__name__, exc)
                classification = Classification(
                    parsed=parsed, status="error", error=msg, message="处理失败: %s" % msg
                )

            fallback_cats = []  # type: List[str]
            if (not classification.categories and args.unmatched_dir
                    and classification.status in ("unmatched", "untagged")):
                fallback_cats = [args.unmatched_dir]

            plan = None  # type: Optional[BookPlan]
            if classification.categories or fallback_cats:
                try:
                    plan = organizer.make_plan(
                        path,
                        classification.categories if classification.categories else fallback_cats,
                        fallback=bool(fallback_cats),
                    )
                except OSError as exc:
                    classification.status = "error"
                    classification.error = "规划目标路径失败: %s" % exc
                    classification.message = classification.error

            item = Item(path=path, parsed=parsed, classification=classification, plan=plan)
            items.append(item)

            if not quiet:
                if classification.status == "classified":
                    out.write("[%d/%d] %s → 分类: %s\n" % (
                        idx, total, path.name, " / ".join(plan.categories if plan else classification.categories)))
                elif classification.status == "error":
                    out.write("[%d/%d] %s → 失败: %s\n" % (
                        idx, total, path.name, classification.error or classification.message))
                else:
                    out.write("[%d/%d] %s → 未匹配: %s\n" % (
                        idx, total, path.name, classification.message))
                out.flush()
    finally:
        if client is not None and hasattr(client, "close"):
            try:
                client.close()
            except Exception:
                pass

    # ---------------------------------------------------------------- 预览 / 确认
    if not quiet:
        _print_plan(items, root, args.keep_source, out)

    executed = False
    if args.dry_run:
        if not quiet:
            out.write("\n预览模式（--dry-run）：未修改任何文件。\n")
    else:
        proceed = bool(args.yes)
        if not proceed:
            prompt = "确认执行以上操作? [y/N] "
            if confirm_func is not None:
                proceed = bool(confirm_func(prompt))
            else:
                answer = _default_confirm(prompt, out)
                if answer is None:
                    err.write("检测到非交互式环境，未执行任何操作。确认执行请添加 --yes。\n")
                    return 2
                proceed = answer
            if not proceed:
                if not quiet:
                    out.write("已取消，未修改任何文件。\n")
                report = _build_report(root, items, args.dry_run, executed=False)
                if args.report:
                    _emit_report_file(report, args.report, err)
                if args.json:
                    out.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
                return 0

        # ------------------------------------------------------------ 执行
        if not quiet:
            out.write("\n开始执行...\n")
            out.flush()
        for idx, item in enumerate(items, 1):
            if item.plan is None:
                continue
            try:
                result = organizer.execute(item.plan)
            except Exception as exc:  # 防御性兜底
                result = ExecutionResult(
                    status="error", message="执行失败: %s: %s" % (type(exc).__name__, exc)
                )
            item.execution = result
            if not quiet:
                label = {
                    "moved": "已移动",
                    "copied": "已复制",
                    "deduplicated": "已去重",
                    "skipped": "已跳过",
                    "error": "失败",
                }.get(result.status, result.status)
                out.write("[%d/%d] %s → %s: %s\n" % (
                    idx, len(items), item.path.name, label, result.message))
                out.flush()
        executed = True

    # ---------------------------------------------------------------- 汇总与报告
    report = _build_report(root, items, args.dry_run, executed=executed)
    if args.report:
        _emit_report_file(report, args.report, err)

    if args.json:
        out.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    else:
        summary = report["summary"]
        out.write("\n汇总:\n")
        out.write("  文件总数: %d\n" % summary["total"])
        out.write("  已分类: %d\n" % summary["classified"])
        out.write("  未匹配/无标签: %d\n" % summary["unmatched"])
        out.write("  失败: %d\n" % summary["errors"])
        if executed:
            out.write("  执行结果: 移动 %d, 复制 %d, 去重 %d, 跳过 %d\n" % (
                summary["moved"], summary["copied"],
                summary["deduplicated"], summary["skipped"]))
        else:
            out.write("  执行结果: %s\n" % (
                "预览模式，未修改文件" if args.dry_run else "已取消，未修改文件"))

    return 1 if report["summary"]["errors"] else 0
