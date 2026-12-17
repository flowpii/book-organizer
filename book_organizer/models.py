# -*- coding: utf-8 -*-
"""数据结构定义。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class ParsedName:
    """从文件名解析出的图书信息。"""

    filename: str
    stem: str            # 原始去扩展名文件名
    clean_stem: str      # 去掉下载站/格式等噪声后的名称
    title: str
    author: Optional[str] = None
    isbn: Optional[str] = None


@dataclass
class Suggestion:
    """豆瓣搜索建议 / 图书条目。"""

    subject_id: str
    title: str
    author: str = ""
    year: str = ""
    url: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {
            "subject_id": self.subject_id,
            "title": self.title,
            "author": self.author,
            "year": self.year,
            "url": self.url,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Suggestion":
        return cls(
            subject_id=str(data.get("subject_id") or ""),
            title=str(data.get("title") or ""),
            author=str(data.get("author") or ""),
            year=str(data.get("year") or ""),
            url=str(data.get("url") or ""),
        )


@dataclass
class IsbnLookup:
    subject_id: str
    title: str = ""


@dataclass
class MatchInfo:
    suggestion: Suggestion
    score: float
    title_score: float
    author_score: Optional[float]
    query: str = ""
    index: int = 0


@dataclass
class Classification:
    parsed: ParsedName
    status: str  # classified / unmatched / untagged / error
    match: Optional[MatchInfo] = None
    tags: List[str] = field(default_factory=list)
    categories: List[str] = field(default_factory=list)
    message: str = ""
    error: Optional[str] = None


@dataclass
class TargetPlan:
    category: str       # 清理后的目录名
    dest: Path
    mode: str           # new / identical / rename / overwrite / skip
    action: str = ""    # move / copy / exists / remove_source / skip


@dataclass
class BookPlan:
    source: Path
    categories: List[str]
    targets: List[TargetPlan] = field(default_factory=list)
    feasible: bool = True
    mode: str = "none"  # move / copy / dedupe / skip / none
    reason: str = ""
    fallback: bool = False


@dataclass
class ExecutionResult:
    status: str  # moved / copied / deduplicated / skipped / error
    actions: List[Dict[str, str]] = field(default_factory=list)
    message: str = ""
    removed_source: bool = False
