# -*- coding: utf-8 -*-
import pytest

from book_organizer.classifier import (
    Classifier,
    author_similarity,
    clean_tags,
    rank_candidates,
    score_candidate,
    select_categories,
    title_similarity,
)
from book_organizer.filename_parser import parse_filename
from book_organizer.models import ParsedName, Suggestion

HUOZHE_TAGS = [
    "余华", "人性", "人生", "活着", "中国文学", "社会", "经典", "小说", "当代文学",
    "生活", "中国", "历史", "真性情", "文学", "中国小说", "苦难", "成长",
    "好书，值得一读", "中国当代文学", "中国现当代文学",
]
SANTI_TAGS = [
    "科幻", "刘慈欣", "三体", "科幻小说", "中国科幻", "硬科幻", "中国", "小说",
    "量子物理", "刘大人的水准", "经典", "哲学", "中国文学", "文学", "科普", "人性",
    "2008", "宇宙", "历史", "悬疑",
]


# ---------------------------------------------------------------------- 标签清洗/选择
def test_select_categories_smart_for_huozhe():
    cats = select_categories(HUOZHE_TAGS, titles=["活着"], authors=["余华"], max_tags=3)
    assert cats == ["中国文学", "经典", "小说"]


def test_select_categories_smart_for_santi():
    cats = select_categories(SANTI_TAGS, titles=["三体"], authors=["刘慈欣"], max_tags=3)
    assert cats == ["科幻", "小说", "量子物理"]


def test_select_categories_top_strategy_keeps_douban_order():
    cats = select_categories(
        HUOZHE_TAGS, titles=["活着"], authors=["余华"], max_tags=3, strategy="top"
    )
    # 作者、书名被过滤，剩下按原顺序取前 3 个
    assert cats == ["人性", "人生", "中国文学"]


def test_max_tags_zero_means_unlimited():
    cats = select_categories(
        HUOZHE_TAGS, titles=["活着"], authors=["余华"], max_tags=0
    )
    assert cats[:3] == ["中国文学", "经典", "小说"]
    assert "当代文学" in cats
    assert "中国现当代文学" not in cats  # 与“中国文学”不冲突？实际包含关系检查见下


def test_nested_tags_are_deduplicated():
    cats = select_categories(
        ["科幻", "科幻小说", "中国科幻", "小说", "量子物理"],
        max_tags=5,
    )
    assert cats == ["科幻", "小说", "量子物理"]


def test_noise_tags_removed():
    tags = ["想读", "好书，值得一读", "pdf", "2008", "作家出版社", "余华",
            "中国", "***新经典***", "a", "   ", "中国文学"]
    cleaned = clean_tags(tags, titles=["活着"], authors=["余华"])
    assert cleaned == ["中国文学"]


def test_title_self_reference_filtered_but_real_category_kept():
    # 标签与书名相同 -> 过滤
    assert clean_tags(["人类简史", "历史"], titles=["人类简史：从动物到上帝"]) == ["历史"]
    # 书名中含分类词，但标签是更短的分类名 -> 保留
    assert clean_tags(["中国文学", "文学史"], titles=["中国文学史"]) == ["中国文学", "文学史"]


def test_author_tag_with_nationality_and_alias_filtered():
    tags = ["[以色列] 尤瓦尔·赫拉利", "赫拉利", "人类学", "历史"]
    cleaned = clean_tags(
        tags,
        titles=["人类简史"],
        authors=["尤瓦尔·赫拉利", "[以色列] 尤瓦尔·赫拉利"],
    )
    assert cleaned == ["人类学", "历史"]


def test_fallback_when_no_category_like_tag():
    cats = select_categories(["成长", "治愈", "生活", "人性"], max_tags=2)
    assert cats == ["成长", "治愈"]


def test_empty_tags_and_noise_only():
    assert select_categories([], max_tags=3) == []
    assert select_categories(["想读", "pdf", "2008"], max_tags=3) == []


# ---------------------------------------------------------------------- 匹配打分
def test_title_similarity_exact_and_containment():
    assert title_similarity("活着", "活着") == 1.0
    assert title_similarity("三体", "三体Ⅱ") > 0.9
    assert title_similarity("Python编程：从入门到实践", "Python编程") > 0.86
    assert title_similarity("活着", "三体") < 0.5


def test_author_similarity_handles_nationality_and_variants():
    assert author_similarity("尤瓦尔·赫拉利", "[以色列] 尤瓦尔·赫拉利") == 1.0
    assert author_similarity("余华", "余华") == 1.0
    assert author_similarity("钱钟书", "钱锺书") >= 0.5
    assert author_similarity("余华", "刘慈欣") < 0.5
    assert author_similarity(None, "余华") is None


def test_rank_candidates_prefers_exact_title_and_author():
    suggestions = [
        Suggestion("3066477", "三体Ⅱ", "刘慈欣", "2008"),
        Suggestion("2567698", "三体", "刘慈欣", "2008"),
    ]
    matches = rank_candidates("三体", "刘慈欣", suggestions, 0.72)
    assert matches[0].suggestion.subject_id == "2567698"
    assert matches[0].score == 1.0


def test_author_mismatch_rejected_for_same_title():
    suggestions = [Suggestion("1", "活着", "刘慈欣")]
    matches = rank_candidates("活着", "余华", suggestions, 0.72)
    assert matches == []
    score, t, a = score_candidate("活着", "余华", suggestions[0])
    assert t == 1.0 and a is not None and a < 0.5 and score < 0.72


def test_title_only_match_when_no_author():
    suggestions = [Suggestion("1", "明朝那些事儿", "当年明月")]
    matches = rank_candidates("明朝那些事儿", None, suggestions, 0.72)
    assert len(matches) == 1
    assert matches[0].author_score is None


# ---------------------------------------------------------------------- Classifier
class FakeClient:
    def __init__(self, search_map=None, tags_map=None, isbn_map=None):
        self.search_map = search_map or {}
        self.tags_map = tags_map or {}
        self.isbn_map = isbn_map or {}
        self.queries = []
        self.tag_lookups = []

    def search(self, query):
        self.queries.append(query)
        return list(self.search_map.get(query, []))

    def get_tags(self, subject_id):
        self.tag_lookups.append(subject_id)
        return list(self.tags_map.get(subject_id, []))

    def lookup_isbn(self, isbn):
        return self.isbn_map.get(isbn)


def test_classifier_happy_path():
    client = FakeClient(
        search_map={"活着": [Suggestion("4913064", "活着", "余华", "2012")]},
        tags_map={"4913064": HUOZHE_TAGS},
    )
    clf = Classifier(client, max_tags=3)
    result = clf.classify(parse_filename("活着 - 余华.epub"))
    assert result.status == "classified"
    assert result.categories == ["中国文学", "经典", "小说"]
    assert result.match is not None and result.match.suggestion.subject_id == "4913064"


def test_classifier_unmatched():
    client = FakeClient(search_map={})
    clf = Classifier(client)
    result = clf.classify(parse_filename("一本不存在的书.epub"))
    assert result.status == "unmatched"
    assert result.categories == []


def test_classifier_tries_next_candidate_when_first_has_no_tags():
    client = FakeClient(
        search_map={"三体": [
            Suggestion("1", "三体", "刘慈欣", "2008"),
            Suggestion("2", "三体", "刘慈欣", "2010"),
        ]},
        tags_map={"1": [], "2": SANTI_TAGS},
    )
    clf = Classifier(client, max_tags=3)
    result = clf.classify(parse_filename("三体 - 刘慈欣.epub"))
    assert result.status == "classified"
    assert result.match.suggestion.subject_id == "2"
    assert client.tag_lookups == ["1", "2"]


def test_classifier_untagged():
    client = FakeClient(
        search_map={"三体": [Suggestion("1", "三体", "刘慈欣")]},
        tags_map={"1": []},
    )
    clf = Classifier(client)
    result = clf.classify(parse_filename("三体 - 刘慈欣.epub"))
    assert result.status == "untagged"
    assert result.categories == []


def test_classifier_isbn_shortcut():
    client = FakeClient(
        isbn_map={"9787506365437": object()},
        tags_map={"4913064": HUOZHE_TAGS},
    )
    # 构造带 subject_id 的 ISBN 返回
    from book_organizer.models import IsbnLookup
    client.isbn_map["9787506365437"] = IsbnLookup("4913064", "活着")
    clf = Classifier(client, max_tags=3)
    result = clf.classify(parse_filename("9787506365437.epub"))
    assert result.status == "classified"
    assert result.categories == ["中国文学", "经典", "小说"]
    assert client.queries == []  # 没有走搜索


def test_classifier_falls_back_to_clean_stem_query():
    client = FakeClient(
        search_map={"活着 - 余华": [Suggestion("4913064", "活着", "余华")]},
        tags_map={"4913064": HUOZHE_TAGS},
    )
    parsed = ParsedName(
        filename="x.epub", stem="x", clean_stem="活着 - 余华",
        title="不存在的书名", author=None,
    )
    clf = Classifier(client)
    result = clf.classify(parsed)
    assert result.status == "classified"
    assert "活着 - 余华" in client.queries


def test_extra_noise_tags():
    cats = select_categories(
        ["中国文学", "小说", "虚构"], extra_noise=["小说"], max_tags=3
    )
    assert cats == ["中国文学"]
