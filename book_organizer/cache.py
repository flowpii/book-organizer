# -*- coding: utf-8 -*-
"""轻量 JSON 文件缓存，避免重复请求豆瓣。"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Optional

DEFAULT_TTL_SECONDS = 30 * 24 * 3600

# 用于区分“缓存未命中”和“缓存了空值”
MISSING = object()


def default_cache_path() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / "book-organizer" / "cache.json"
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / "book-organizer" / "cache.json"
    return Path.home() / ".cache" / "book-organizer" / "cache.json"


class JsonCache:
    def __init__(
        self,
        path: Optional[str] = None,
        ttl: Optional[int] = DEFAULT_TTL_SECONDS,
        enabled: bool = True,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(path) if path else default_cache_path()
        self.ttl = ttl
        self.enabled = enabled
        self._clock = clock
        self._data = {}  # type: dict
        self._dirty = False
        if enabled:
            self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._data = {}
            return
        if isinstance(raw, dict) and isinstance(raw.get("entries"), dict):
            self._data = raw["entries"]
        else:
            self._data = {}

    def get(self, key: str) -> Any:
        if not self.enabled:
            return MISSING
        entry = self._data.get(key)
        if not isinstance(entry, dict):
            return MISSING
        ts = entry.get("ts", 0)
        try:
            expired = self.ttl is not None and (self._clock() - float(ts)) > self.ttl
        except (TypeError, ValueError):
            expired = True
        if expired:
            return MISSING
        return entry.get("value", None)

    def set(self, key: str, value: Any) -> None:
        if not self.enabled:
            return
        self._data[key] = {"ts": self._clock(), "value": value}
        self._dirty = True
        self.save()

    def save(self) -> None:
        if not self.enabled or not self._dirty:
            return
        tmp_name = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".book-organizer-cache-", suffix=".tmp", dir=str(self.path.parent)
            )
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "entries": self._data}, fh, ensure_ascii=False)
            os.replace(tmp_name, str(self.path))
            tmp_name = None
            self._dirty = False
        except OSError:
            # 缓存写入失败不影响主流程
            pass
        finally:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
