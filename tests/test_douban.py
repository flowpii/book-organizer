# -*- coding: utf-8 -*-
import json

import pytest
import requests

from book_organizer.cache import JsonCache
from book_organizer.douban import (
    DoubanBlockedError,
    DoubanClient,
    DoubanError,
    DoubanNetworkError,
)


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, text="", url="", headers=None):
        self.status_code = status_code
        self._json_data = json_data
        self._has_json = json_data is not None
        self.text = text
        self.url = url
        self.headers = headers or {}

    def json(self):
        if not self._has_json:
            raise ValueError("not json")
        return self._json_data


class FakeSession:
    def __init__(self, responses, headers=None):
        self.responses = list(responses)
        self.calls = []
        self.headers = headers or {}
        self.closed = False

    def request(self, method, url, timeout=None, **kwargs):
        self.calls.append({"method": method, "url": url, "timeout": timeout, "kwargs": kwargs})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        self.closed = True


def make_client(responses, tmp_path=None, **kwargs):
    session = FakeSession(responses)
    cache = None
    if tmp_path is not None:
        cache = JsonCache(str(tmp_path / "cache.json"))
    client = DoubanClient(session=session, cache=cache, delay=0, **kwargs)
    return client, session


# ---------------------------------------------------------------------- 搜索
def test_search_parses_results_and_uses_cache(tmp_path):
    payload = [
        {"id": "4913064", "title": "活着", "author_name": "余华", "year": "2012",
         "url": "https://book.douban.com/subject/4913064/", "type": "b"},
        {"id": "999", "title": "非图书", "type": "m"},
        {"id": "", "title": "无 id"},
    ]
    client, session = make_client([FakeResponse(json_data=payload)], tmp_path)
    results = client.search("活着")
    assert len(results) == 1
    assert results[0].subject_id == "4913064"
    assert results[0].title == "活着"
    assert results[0].author == "余华"
    assert session.calls[0]["url"] == "https://book.douban.com/j/subject_suggest"
    assert session.calls[0]["kwargs"]["params"] == {"q": "活着"}

    # 第二次走缓存，不再请求
    results2 = client.search("活着")
    assert [s.subject_id for s in results2] == ["4913064"]
    assert len(session.calls) == 1


def test_search_refresh_bypasses_cache(tmp_path):
    payload = [{"id": "1", "title": "活着", "author_name": "余华", "type": "b"}]
    client, session = make_client(
        [FakeResponse(json_data=payload), FakeResponse(json_data=payload)],
        tmp_path, refresh=True,
    )
    assert client.search("活着")[0].subject_id == "1"
    assert client.search("活着")[0].subject_id == "1"
    assert len(session.calls) == 2


def test_search_non_json_raises_blocked():
    client, _ = make_client([FakeResponse(status_code=200, text="<html>captcha</html>")])
    with pytest.raises(DoubanBlockedError):
        client.search("活着")


def test_search_empty_query_no_request():
    client, session = make_client([])
    assert client.search("   ") == []
    assert session.calls == []


# ---------------------------------------------------------------------- 重试 / 错误
def test_retry_on_429_then_success():
    sleeps = []
    payload = [{"id": "1", "title": "活着", "author_name": "余华", "type": "b"}]
    client, session = make_client(
        [FakeResponse(status_code=429), FakeResponse(json_data=payload)],
        sleep=sleeps.append, retries=2,
    )
    assert client.search("活着")[0].subject_id == "1"
    assert len(session.calls) == 2
    assert sleeps == [1.0]


def test_retry_after_header_is_honored():
    sleeps = []
    payload = [{"id": "1", "title": "活着", "author_name": "余华", "type": "b"}]
    client, _ = make_client(
        [
            FakeResponse(status_code=503, headers={"Retry-After": "3"}),
            FakeResponse(json_data=payload),
        ],
        sleep=sleeps.append, retries=1,
    )
    assert client.search("活着")
    assert sleeps == [3.0]


def test_retries_exhausted_raises():
    client, session = make_client(
        [FakeResponse(status_code=500), FakeResponse(status_code=500)],
        sleep=lambda _: None, retries=1,
    )
    with pytest.raises(DoubanError):
        client.search("活着")
    assert len(session.calls) == 2


def test_blocked_status_raises_immediately():
    client, session = make_client([FakeResponse(status_code=403)])
    with pytest.raises(DoubanBlockedError):
        client.search("活着")
    assert len(session.calls) == 1


def test_network_error_retried_then_raises():
    client, session = make_client(
        [requests.Timeout("timeout"), requests.Timeout("timeout")],
        sleep=lambda _: None, retries=1,
    )
    with pytest.raises(DoubanNetworkError):
        client.search("活着")
    assert len(session.calls) == 2


# ---------------------------------------------------------------------- 标签
def test_get_tags_from_api_and_cache(tmp_path):
    client, session = make_client(
        [FakeResponse(json_data={"tags": ["科幻", "小说", "科幻", " "]}),],
        tmp_path,
    )
    tags = client.get_tags("2567698")
    assert tags == ["科幻", "小说"]
    assert "/book/2567698/tags" in session.calls[0]["url"]
    assert client.get_tags("2567698") == ["科幻", "小说"]
    assert len(session.calls) == 1


def test_get_tags_falls_back_to_page_criteria():
    html = (
        "<script>criteria = '7:余华|7:人性|7:中国文学|3:/subject/4913064/';</script>"
    )
    client, session = make_client([
        FakeResponse(status_code=404),
        FakeResponse(status_code=200, text=html),
    ])
    tags = client.get_tags("4913064")
    assert tags == ["余华", "人性", "中国文学"]
    assert len(session.calls) == 2
    assert session.calls[1]["url"] == "https://book.douban.com/subject/4913064/"


def test_get_tags_falls_back_to_old_html_structure():
    html = (
        '<div id="db-tags-section" class="tags">'
        '<a href="/tag/小说">小说</a><a href="/tag/经典">经典</a></div>'
    )
    client, _ = make_client([
        FakeResponse(status_code=404),
        FakeResponse(status_code=200, text=html),
    ])
    assert client.get_tags("1") == ["小说", "经典"]


def test_get_tags_empty_cache(tmp_path):
    client, session = make_client(
        [FakeResponse(json_data={"tags": []}), FakeResponse(status_code=200, text="<html></html>")],
        tmp_path,
    )
    assert client.get_tags("1") == []
    assert client.get_tags("1") == []
    # 第一次：标签接口 + 页面兜底各一次；第二次命中缓存
    assert len(session.calls) == 2


# ---------------------------------------------------------------------- ISBN
def test_lookup_isbn_redirects_to_subject(tmp_path):
    html = "<html><head><title>\n  活着 (豆瓣)\n</title></head></html>"
    client, session = make_client([
        FakeResponse(status_code=200, text=html, url="https://book.douban.com/subject/4913064/")
    ], tmp_path)
    lookup = client.lookup_isbn("978-7-5063-6543-7")
    assert lookup is not None
    assert lookup.subject_id == "4913064"
    assert lookup.title == "活着"
    assert session.calls[0]["url"] == "https://book.douban.com/isbn/9787506365437/"
    assert session.calls[0]["kwargs"]["allow_redirects"] is True

    # 缓存命中
    lookup2 = client.lookup_isbn("9787506365437")
    assert lookup2.subject_id == "4913064"
    assert len(session.calls) == 1


def test_lookup_isbn_not_found(tmp_path):
    client, session = make_client(
        [FakeResponse(status_code=404), FakeResponse(status_code=200, text="", url="https://book.douban.com/subject_search")],
        tmp_path,
    )
    assert client.lookup_isbn("9780000000000") is None
    assert client.lookup_isbn("9780000000000") is None
    assert len(session.calls) == 1  # 负数结果也缓存
