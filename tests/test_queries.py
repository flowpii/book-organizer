# -*- coding: utf-8 -*-
from book_organizer.classifier import _too_long_containment
from book_organizer.filename_parser import parse_filename
from book_organizer.queries import build_search_queries


def _queries(name):
    return build_search_queries(parse_filename(name))


def test_book_bracket_title_first():
    assert _queries("《思考，快与慢》.epub")[0] == "思考，快与慢"


def test_bracket_description_not_treated_as_title():
    qs = _queries("噪声（诺贝尔经济学奖得主继《思考，快与慢》后全新力作）.pdf")
    assert qs[0] == "噪声"
    assert "思考，快与慢" not in qs


def test_leading_category_bracket_is_not_title():
    qs = _queries("【批判性思维】学会提问：批判性思维指南（第7版）.pdf")
    assert qs[0] == "学会提问：批判性思维指南"
    assert "批判性思维" not in qs
    assert qs[1] == "学会提问"


def test_colon_prefix_noise_and_author_dash_reorder():
    qs = _queries("香港大学推荐的50本经典书籍04：房龙-宽容（中文.pdf")
    assert "宽容" in qs[:3]


def test_space_author_prefix_picks_numbered_title_first():
    qs = _queries("马克思 1844年经济学-哲学手稿 1979年出版.pdf")
    idx = qs.index("1844年经济学-哲学手稿")
    assert idx < qs.index("马克思 1844年经济学-哲学手稿")


def test_leading_number_stripped_as_fallback():
    qs = _queries("20极简法则.pdf")
    assert "极简法则" in qs
    assert "种认知偏差" not in _queries("50种认知偏差.pdf")


def test_plus_combined_titles():
    qs = _queries("非暴力沟通+非暴力实践手册：爱的语言练习本.pdf")
    assert qs[1] == "非暴力沟通实践手册"


def test_too_long_containment_guard():
    assert _too_long_containment("华为基本法", "要学就学真华为——从《华为基本法》到华为基本做法")
    assert not _too_long_containment("宽容", "典藏房龙：宽容（下）")
    assert not _too_long_containment("食物如何改变我们人类和全球历史", "吃：食物如何改变我们人类和全球历史")
