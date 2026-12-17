# -*- coding: utf-8 -*-
"""文件系统操作：扫描图书、规划目标路径、移动/复制、冲突处理与失败回滚。"""
from __future__ import annotations

import errno
import hashlib
import os
import re
import shutil
import stat
import uuid
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Union

from .models import BookPlan, ExecutionResult, TargetPlan
from .filename_parser import SUPPORTED_EXTENSIONS

_INVALID_DIR_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED = (
    {"CON", "PRN", "AUX", "NUL"}
    | {"COM%d" % i for i in range(1, 10)}
    | {"LPT%d" % i for i in range(1, 10)}
)
SKIP_FILENAMES = {"thumbs.db", "desktop.ini"}

CONFLICT_POLICIES = ("rename", "skip", "overwrite")


class OrganizerError(Exception):
    pass


def sanitize_dirname(name: Optional[str]) -> str:
    """把标签转换成在各平台都合法的目录名。"""
    if name is None:
        return ""
    s = str(name).replace("　", " ")
    s = _INVALID_DIR_CHARS_RE.sub("_", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = s.rstrip(" .")
    if not s or s in (".", ".."):
        return ""
    if s.upper() in _WINDOWS_RESERVED:
        s = "_" + s
    if len(s) > 80:
        s = s[:80].rstrip(" .")
    return s


def sanitize_categories(categories: Iterable[str]) -> List[str]:
    result = []  # type: List[str]
    seen = set()  # type: Set[str]
    for cat in categories or []:
        clean = sanitize_dirname(cat)
        if not clean:
            continue
        key = os.path.normcase(clean)
        if key in seen:
            continue
        seen.add(key)
        result.append(clean)
    return result


def parse_extensions(raw: Union[str, Iterable[str]]) -> Set[str]:
    if isinstance(raw, str):
        items = raw.split(",")  # type: Iterable[str]
    else:
        items = raw
    result = set()  # type: Set[str]
    for item in items:
        ext = str(item).strip().lower()
        if not ext:
            continue
        if not ext.startswith("."):
            ext = "." + ext
        result.add(ext)
    return result


def scan_books(root: Path, extensions: Union[str, Iterable[str]] = SUPPORTED_EXTENSIONS) -> List[Path]:
    """只扫描根目录下的图书文件（不递归进入分类目录）。"""
    root = Path(root)
    exts = parse_extensions(extensions)
    books = []  # type: List[Path]
    try:
        entries = list(root.iterdir())
    except OSError as exc:
        raise OrganizerError("无法读取目录 %s: %s" % (root, exc)) from exc
    for entry in entries:
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue
        name = entry.name
        if name.startswith("."):
            continue
        if name.lower() in SKIP_FILENAMES:
            continue
        if entry.suffix.lower() not in exts:
            continue
        books.append(entry)
    books.sort(key=lambda p: p.name.lower())
    return books


def _rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(str(path), "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _same_content(a: Path, b: Path) -> bool:
    try:
        if not b.is_file():
            return False
        if a.stat().st_size != b.stat().st_size:
            return False
        return _sha256(a) == _sha256(b)
    except OSError:
        return False


def _action(root: Path, target: TargetPlan, action: str) -> Dict[str, str]:
    return {
        "category": target.category,
        "dest": _rel(root, target.dest),
        "action": action,
    }


class Organizer:
    def __init__(
        self,
        root: Path,
        *,
        keep_source: bool = False,
        on_conflict: str = "rename",
    ) -> None:
        if on_conflict not in CONFLICT_POLICIES:
            raise ValueError("on_conflict 必须是 %s 之一" % ", ".join(CONFLICT_POLICIES))
        self.root = Path(root)
        self.keep_source = bool(keep_source)
        self.on_conflict = on_conflict

    # ------------------------------------------------------------------ 规划
    @staticmethod
    def _occupied(path: Path, reserved: Optional[Set[Path]] = None) -> bool:
        if reserved is not None and path in reserved:
            return True
        try:
            return path.exists()
        except OSError:
            return True

    def _unique_dest(self, directory: Path, filename: str, reserved: Optional[Set[Path]] = None) -> Path:
        stem = Path(filename).stem
        suffix = Path(filename).suffix
        for i in range(1, 10000):
            candidate = directory / ("%s (%d)%s" % (stem, i, suffix))
            if not self._occupied(candidate, reserved):
                return candidate
        raise OrganizerError("无法为 %s 生成不冲突的文件名" % filename)

    def _resolve_target(
        self,
        directory: Path,
        filename: str,
        source: Path,
        category: str,
        reserved: Optional[Set[Path]] = None,
    ) -> TargetPlan:
        dest = directory / filename
        if not self._occupied(dest, reserved):
            return TargetPlan(category=category, dest=dest, mode="new")
        if dest.is_file() and _same_content(source, dest):
            return TargetPlan(category=category, dest=dest, mode="identical")
        if self.on_conflict == "skip":
            return TargetPlan(category=category, dest=dest, mode="skip")
        if self.on_conflict == "overwrite" and not dest.is_dir():
            return TargetPlan(category=category, dest=dest, mode="overwrite")
        alt = self._unique_dest(directory, filename, reserved)
        return TargetPlan(category=category, dest=alt, mode="rename")

    def make_plan(
        self,
        source: Path,
        categories: Sequence[str],
        *,
        fallback: bool = False,
    ) -> BookPlan:
        """生成执行计划（只读文件系统，不修改任何内容）。"""
        source = Path(source)
        clean_cats = sanitize_categories(categories)
        plan = BookPlan(source=source, categories=clean_cats, fallback=fallback)
        if not clean_cats:
            plan.feasible = False
            plan.mode = "none"
            plan.reason = "没有可用的分类目录名"
            return plan

        reserved = set()  # type: Set[Path]
        for cat in clean_cats:
            target = self._resolve_target(
                self.root / cat, source.name, source, cat, reserved
            )
            plan.targets.append(target)
            if target.mode in ("new", "rename"):
                reserved.add(target.dest)

        modes = [t.mode for t in plan.targets]
        if self.on_conflict == "skip" and "skip" in modes:
            plan.feasible = False
            plan.mode = "skip"
            plan.reason = "目标目录已存在同名但内容不同的文件（--on-conflict skip）"
            return plan

        if len(plan.targets) == 1 and not self.keep_source and modes[0] != "identical":
            plan.mode = "move"
            plan.targets[0].action = "move"
            return plan

        if all(m == "identical" for m in modes):
            plan.mode = "dedupe"
            for t in plan.targets:
                t.action = "exists"
            if not self.keep_source and len(plan.targets) == 1:
                plan.targets[0].action = "remove_source"
            return plan

        plan.mode = "copy"
        for t in plan.targets:
            t.action = "copy" if t.mode != "identical" else "exists"
        return plan

    # ------------------------------------------------------------------ 执行
    def execute(self, plan: BookPlan) -> ExecutionResult:
        if not plan.feasible:
            return ExecutionResult("skipped", [], plan.reason or "计划不可执行")
        source = Path(plan.source)
        if not source.is_file():
            return ExecutionResult("error", [], "源文件不存在或不是文件: %s" % source.name)
        categories = sanitize_categories(plan.categories)
        if not categories:
            return ExecutionResult("error", [], "没有可用的分类目录名")

        # 执行前按当前文件系统状态重新解析，避免规划后目录发生变化
        reserved = set()  # type: Set[Path]
        targets = []  # type: List[TargetPlan]
        try:
            for cat in categories:
                target = self._resolve_target(
                    self.root / cat, source.name, source, cat, reserved
                )
                targets.append(target)
                if target.mode in ("new", "rename"):
                    reserved.add(target.dest)
        except OrganizerError as exc:
            return ExecutionResult("error", [], str(exc))

        modes = [t.mode for t in targets]
        if self.on_conflict == "skip" and "skip" in modes:
            return ExecutionResult(
                "skipped", [], "目标目录已存在同名但内容不同的文件（--on-conflict skip），已跳过"
            )

        # 单分类（或仅一个目标）且不保留源文件：直接移动
        if len(targets) == 1 and not self.keep_source and modes[0] != "identical":
            target = targets[0]
            try:
                target.dest.parent.mkdir(parents=True, exist_ok=True)
                if target.mode == "overwrite":
                    self._move_overwrite(source, target.dest)
                else:
                    self._move_new(source, target.dest)
            except OSError as exc:
                return ExecutionResult("error", [], "移动失败: %s" % exc)
            return ExecutionResult(
                "moved",
                [_action(self.root, target, "move")],
                "已移动到 %s" % _rel(self.root, target.dest),
                removed_source=True,
            )

        # 复制路径：多分类目录，或 --keep-source
        created = []  # type: List[Path]
        actions = []  # type: List[Dict[str, str]]
        try:
            for target in targets:
                target.dest.parent.mkdir(parents=True, exist_ok=True)
                if target.mode == "identical":
                    actions.append(_action(self.root, target, "exists"))
                    continue
                self._copy_atomic(
                    source, target.dest, overwrite=(target.mode == "overwrite")
                )
                created.append(target.dest)
                actions.append(_action(self.root, target, "copy"))
        except OSError as exc:
            for path in reversed(created):
                try:
                    if path.exists():
                        path.unlink()
                except OSError:
                    pass
            return ExecutionResult("error", [], "复制失败，已回滚本次复制: %s" % exc)

        if not created:
            # 所有目标目录中都已存在相同内容的文件
            if self.keep_source:
                return ExecutionResult(
                    "deduplicated", actions, "各目标目录中均已存在相同文件，保留源文件"
                )
            try:
                self._delete_source(source)
            except OSError as exc:
                return ExecutionResult(
                    "error", actions, "目标目录已存在相同文件，但删除源文件失败: %s" % exc
                )
            return ExecutionResult(
                "deduplicated",
                actions,
                "各目标目录中均已存在相同文件，已删除源文件",
                removed_source=True,
            )

        skipped_existing = len(targets) - len(created)
        if self.keep_source:
            msg = "已复制到 %d 个分类目录（保留源文件）" % len(created)
            if skipped_existing:
                msg += "，另有 %d 个目录已存在相同文件" % skipped_existing
            return ExecutionResult("copied", actions, msg, removed_source=False)

        try:
            self._delete_source(source)
        except OSError as exc:
            return ExecutionResult(
                "copied",
                actions,
                "已复制到 %d 个分类目录，但删除源文件失败: %s" % (len(created), exc),
                removed_source=False,
            )

        if len(targets) > 1:
            msg = "已复制到 %d 个分类目录并删除源文件" % len(created)
        else:
            msg = "已复制到 %s 并删除源文件" % _rel(self.root, created[0])
        if skipped_existing:
            msg += "（另有 %d 个目录已存在相同文件）" % skipped_existing
        return ExecutionResult("copied", actions, msg, removed_source=True)

    # ------------------------------------------------------------------ 底层文件操作
    @staticmethod
    def _copy_atomic(source: Path, dest: Path, overwrite: bool) -> None:
        tmp = dest.parent / (".book-organizer-%s.tmp" % uuid.uuid4().hex)
        try:
            shutil.copy2(str(source), str(tmp))
            if not overwrite and dest.exists():
                raise FileExistsError(str(dest))
            os.replace(str(tmp), str(dest))
        except BaseException:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            raise

    @staticmethod
    def _move_new(source: Path, dest: Path) -> None:
        if dest.exists():
            raise FileExistsError(str(dest))
        shutil.move(str(source), str(dest))

    def _move_overwrite(self, source: Path, dest: Path) -> None:
        try:
            os.replace(str(source), str(dest))
        except OSError as exc:
            # 跨磁盘时 os.replace 会失败，退化为“原子复制 + 删除源文件”
            if getattr(exc, "errno", None) != errno.EXDEV and getattr(exc, "winerror", None) != 17:
                raise
            self._copy_atomic(source, dest, overwrite=True)
            self._delete_source(source)

    @staticmethod
    def _delete_source(source: Path) -> None:
        try:
            source.unlink()
        except PermissionError:
            try:
                os.chmod(str(source), stat.S_IWRITE)
            except OSError:
                pass
            source.unlink()
