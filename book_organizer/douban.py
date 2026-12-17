# -*- coding: utf-8 -*-
"""豆瓣网访问客户端：搜索建议、图书标签、ISBN 查询。"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Dict, List, Optional

import requests

from .cache import MISSING, JsonCache
from .models import IsbnLookup, Suggestion

SUGGEST_URL = "https://book.douban.com/j/subject_suggest"
TAGS_API_URL = "https://m.douban.com/rexxar/api/v2/book/{sid}/tags"
SUBJECT_URL = "https://book.douban.com/subject/{sid}/"
ISBN_URL = "https://book.douban.com/isbn/{isbn}/"

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_RETRY_STATUS = (429, 500, 502, 503, 504)
_BLOCK_STATUS = (403, 418)


class DoubanError(Exception):
    """豆瓣访问相关错误的基类。"""


class DoubanNetworkError(DoubanError):
    """网络异常或超时。"""


class DoubanBlockedError(DoubanError):
    """请求被豆瓣拒绝（反爬/限流）。"""


def _extract_page_title(html: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.S | re.I)
    if not m:
        return ""
    title = re.sub(r"\s+", " ", m.group(1)).strip()
    title = re.sub(r"\s*[\(（]豆瓣[\)）]\s*$", "", title).strip()
    return title


class DoubanClient:
    def __init__(
        self,
        cache: Optional[JsonCache] = None,
        delay: float = 1.5,
        timeout: float = 15.0,
        retries: int = 3,
        refresh: bool = False,
        session: Optional[Any] = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cache = cache
        self.delay = max(0.0, float(delay))
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self.refresh = bool(refresh)
        self._sleep = sleep
        self._clock = clock
        self._last_request_at = None  # type: Optional[float]
        self._owns_session = session is None
        if session is None:
            session = requests.Session()
            session.headers.update({
                "User-Agent": DEFAULT_USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Referer": "https://book.douban.com/",
            })
        self.session = session

    # ------------------------------------------------------------------ 基础
    def close(self) -> None:
        if self._owns_session:
            try:
                self.session.close()
            except Exception:
                pass

    def __enter__(self) -> "DoubanClient":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _cache_get(self, key: str) -> Any:
        if self.cache is None or self.refresh:
            return MISSING
        return self.cache.get(key)

    def _cache_set(self, key: str, value: Any) -> None:
        if self.cache is not None:
            self.cache.set(key, value)

    def _wait(self) -> None:
        if self.delay <= 0:
            return
        now = self._clock()
        if self._last_request_at is not None:
            remaining = self.delay - (now - self._last_request_at)
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_at = self._clock()

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(8.0, 1.0 * (2 ** attempt))

    @staticmethod
    def _retry_after(resp: Any) -> Optional[float]:
        headers = getattr(resp, "headers", None) or {}
        value = headers.get("Retry-After")
        if value is None:
            return None
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            return None
        if seconds < 0:
            return 0.0
        return min(seconds, 60.0)

    def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        attempts = self.retries + 1
        for attempt in range(attempts):
            self._wait()
            try:
                resp = self.session.request(method, url, timeout=self.timeout, **kwargs)
            except requests.RequestException as exc:
                if attempt + 1 < attempts:
                    self._sleep(self._backoff(attempt))
                    continue
                raise DoubanNetworkError("请求豆瓣失败: %s" % exc) from exc
            self._last_request_at = self._clock()
            status = getattr(resp, "status_code", 0)
            if status in _RETRY_STATUS:
                if attempt + 1 < attempts:
                    wait = self._retry_after(resp) or self._backoff(attempt)
                    self._sleep(wait)
                    continue
                raise DoubanError("豆瓣接口暂时不可用 (HTTP %s): %s" % (status, url))
            if status in _BLOCK_STATUS:
                raise DoubanBlockedError(
                    "豆瓣拒绝了请求 (HTTP %s)，可能触发了访问限制；"
                    "请稍后再试，或增大 --delay 间隔" % status
                )
            return resp
        raise DoubanError("请求豆瓣失败: %s" % url)

    # ------------------------------------------------------------------ 搜索
    def search(self, query: str) -> List[Suggestion]:
        q = (query or "").strip()
        if not q:
            return []
        key = "suggest:%s" % q
        cached = self._cache_get(key)
        if cached is not MISSING and isinstance(cached, list):
            try:
                return [Suggestion.from_dict(x) for x in cached if isinstance(x, dict)]
            except Exception:
                pass

        resp = self._request("GET", SUGGEST_URL, params={"q": q})
        status = getattr(resp, "status_code", 0)
        if status != 200:
            raise DoubanError("豆瓣搜索失败 (HTTP %s): %s" % (status, q))
        try:
            raw = resp.json()
        except ValueError as exc:
            raise DoubanBlockedError(
                "豆瓣搜索接口返回了非 JSON 内容（可能被限制访问），请稍后重试"
            ) from exc
        if not isinstance(raw, list):
            raise DoubanError("豆瓣搜索接口返回格式异常")

        results = []  # type: List[Suggestion]
        for item in raw:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            if kind not in (None, "", "b"):
                continue
            sid = str(item.get("id") or "").strip()
            title = str(item.get("title") or "").strip()
            if not sid or not title:
                continue
            results.append(Suggestion(
                subject_id=sid,
                title=title,
                author=str(item.get("author_name") or "").strip(),
                year=str(item.get("year") or "").strip(),
                url=str(item.get("url") or "").strip(),
            ))
        self._cache_set(key, [s.to_dict() for s in results])
        return results

    # ------------------------------------------------------------------ 标签
    def get_tags(self, subject_id: str) -> List[str]:
        sid = str(subject_id or "").strip()
        if not sid:
            return []
        key = "tags:%s" % sid
        cached = self._cache_get(key)
        if cached is not MISSING and isinstance(cached, list):
            return [str(x).strip() for x in cached if str(x).strip()]

        api_error = None  # type: Optional[DoubanError]
        tags = []  # type: List[str]
        try:
            tags = self._fetch_tags_api(sid)
        except DoubanBlockedError:
            raise
        except DoubanError as exc:
            api_error = exc

        if not tags:
            try:
                page_tags = self._fetch_tags_from_page(sid)
            except DoubanBlockedError:
                raise
            except DoubanError as exc:
                if api_error is not None:
                    raise api_error
                raise exc
            if page_tags:
                tags = page_tags
            elif api_error is not None:
                raise api_error

        tags = _dedupe(tags)
        self._cache_set(key, tags)
        return tags

    def _fetch_tags_api(self, sid: str) -> List[str]:
        url = TAGS_API_URL.format(sid=sid)
        resp = self._request("GET", url, headers={"Referer": SUBJECT_URL.format(sid=sid)})
        status = getattr(resp, "status_code", 0)
        if status == 404:
            return []
        if status != 200:
            raise DoubanError("获取豆瓣标签失败 (HTTP %s): %s" % (status, sid))
        try:
            data = resp.json()
        except ValueError as exc:
            raise DoubanError("豆瓣标签接口返回了非 JSON 内容") from exc
        if not isinstance(data, dict):
            return []
        raw_tags = data.get("tags")
        if not isinstance(raw_tags, list):
            return []
        return [str(t).strip() for t in raw_tags if str(t).strip()]

    def _fetch_tags_from_page(self, sid: str) -> List[str]:
        url = SUBJECT_URL.format(sid=sid)
        resp = self._request("GET", url)
        status = getattr(resp, "status_code", 0)
        if status == 404:
            return []
        if status != 200:
            raise DoubanError("获取豆瓣图书页面失败 (HTTP %s): %s" % (status, sid))
        html = getattr(resp, "text", "") or ""
        tags = []  # type: List[str]

        # 页面广告脚本中的 criteria = '7:标签1|7:标签2|...'
        m = re.search(r"criteria\s*=\s*['\"]([^'\"]*)['\"]", html)
        if m:
            for part in m.group(1).split("|"):
                part = part.strip()
                if part.startswith("7:"):
                    tag = part[2:].strip().replace("\\'", "'").replace('\\"', '"')
                    if tag:
                        tags.append(tag)

        # 旧版页面结构：<div id="db-tags-section"> ... <a>标签</a> ... </div>
        if not tags:
            sec = re.search(
                r"id=['\"]db-tags-section['\"][^>]*>(.*?)</div>", html, re.S | re.I
            )
            if sec:
                for anchor in re.findall(r"<a\b[^>]*>(.*?)</a>", sec.group(1), re.S | re.I):
                    tag = re.sub(r"<[^>]+>", "", anchor).strip()
                    if tag:
                        tags.append(tag)
        return tags

    # ------------------------------------------------------------------ ISBN
    def lookup_isbn(self, isbn: str) -> Optional[IsbnLookup]:
        digits = re.sub(r"[^0-9Xx]", "", isbn or "").upper()
        if not digits:
            return None
        key = "isbn:%s" % digits
        cached = self._cache_get(key)
        if cached is not MISSING and isinstance(cached, dict):
            sid = cached.get("subject_id")
            if sid:
                return IsbnLookup(subject_id=str(sid), title=str(cached.get("title") or ""))
            return None

        url = ISBN_URL.format(isbn=digits)
        resp = self._request("GET", url, allow_redirects=True)
        status = getattr(resp, "status_code", 0)
        if status == 404:
            self._cache_set(key, {"subject_id": None, "title": ""})
            return None
        final_url = getattr(resp, "url", "") or ""
        m = re.search(r"/subject/(\d+)", final_url)
        if not m:
            self._cache_set(key, {"subject_id": None, "title": ""})
            return None
        if status != 200:
            raise DoubanError("ISBN 查询失败 (HTTP %s): %s" % (status, isbn))
        sid = m.group(1)
        title = _extract_page_title(getattr(resp, "text", "") or "")
        self._cache_set(key, {"subject_id": sid, "title": title})
        return IsbnLookup(subject_id=sid, title=title)


def _dedupe(items: List[str]) -> List[str]:
    seen = set()
    result = []  # type: List[str]
    for item in items:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result
