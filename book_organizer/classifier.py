# -*- coding: utf-8 -*-
"""标签清洗、分类选择，以及基于豆瓣结果匹配图书。"""
from __future__ import annotations

import difflib
import re
from typing import Iterable, List, Optional, Sequence, Set, Tuple

from .douban import SUBJECT_URL, DoubanClient
from .models import Classification, MatchInfo, ParsedName, Suggestion
from .queries import build_search_queries
from .textutil import normalize_compare, strip_author_suffix, strip_nationality
from .vocab import (
    ALWAYS_NOISE_NORM,
    COUNTRY_ONLY_NORM,
    NOISE_SUBSTRINGS,
    PUBLISHER_SUFFIXES,
    is_category_like,
)

_TAG_PUNCT_RE = re.compile(r"[，,。!！?？;；:：、/\\|~～*\"“”‘’]")


# ---------------------------------------------------------------------- 标签清洗
def author_tokens(authors: Iterable[Optional[str]]) -> Set[str]:
    """把作者名（可能多个、带国籍/“著”）转换成用于比对/过滤的归一化 token。"""
    tokens = set()  # type: Set[str]
    for author in authors:
        if not author:
            continue
        core, _ = strip_nationality(str(author).strip())
        core = strip_author_suffix(core)
        for part in re.split(r"[/、,，;；&]", core):
            part = part.strip()
            if not part:
                continue
            norm = normalize_compare(part)
            if len(norm) >= 2:
                tokens.add(norm)
            if part.isascii():
                for word in re.split(r"\s+", part):
                    wn = normalize_compare(word)
                    if len(wn) >= 3:
                        tokens.add(wn)
    return tokens


def title_cores(titles: Iterable[Optional[str]]) -> Set[str]:
    """书名及其主标题（去掉副标题/版本括号）的归一化形式。"""
    cores = set()  # type: Set[str]
    for title in titles:
        if not title:
            continue
        text = str(title).strip()
        full = normalize_compare(text)
        if full:
            cores.add(full)
        main = re.split(r"[：:（(【\[]", text, 1)[0]
        mn = normalize_compare(main)
        if len(mn) >= 2:
            cores.add(mn)
        main2 = re.split(r"\s+[-–—]\s+", text, 1)[0]
        m2 = normalize_compare(main2)
        if len(m2) >= 2:
            cores.add(m2)
    return cores


def _is_noise_tag(
    tag: str,
    norm: str,
    t_cores: Set[str],
    a_tokens: Set[str],
    extra_noise: Set[str],
) -> bool:
    if not norm or norm in extra_noise:
        return True
    length = len(tag)
    if length < 2:
        return True
    if tag.isascii():
        if length > 24:
            return True
    elif length > 12:
        return True
    if _TAG_PUNCT_RE.search(tag):
        return True
    low = tag.lower()
    if norm in ALWAYS_NOISE_NORM:
        return True
    for token in NOISE_SUBSTRINGS:
        if token in low:
            return True
    if norm.isdigit():
        return True
    if norm in COUNTRY_ONLY_NORM:
        return True
    if tag.endswith(PUBLISHER_SUFFIXES) or low.endswith(("press", "publishing")):
        return True
    if not any(ch.isalnum() for ch in tag):
        return True

    # 与书名自身重复的标签（如《活着》的标签“活着”）
    for tc in t_cores:
        if norm == tc:
            return True
        if tc in norm and len(norm) <= len(tc) + 4:
            return True

    # 作者名 / 含作者名的标签
    for an in a_tokens:
        if norm == an:
            return True
        if len(norm) >= 2 and len(an) >= 2 and (norm in an or an in norm):
            return True
    return False


def clean_tags(
    raw_tags: Iterable[str],
    *,
    titles: Iterable[Optional[str]] = (),
    authors: Iterable[Optional[str]] = (),
    extra_noise: Iterable[str] = (),
) -> List[str]:
    t_cores = title_cores(titles)
    a_tokens = author_tokens(authors)
    extra = {normalize_compare(x) for x in extra_noise if normalize_compare(x)}
    seen = set()  # type: Set[str]
    result = []  # type: List[str]
    for raw in raw_tags or []:
        tag = re.sub(r"\s+", " ", str(raw or "")).strip()
        if not tag:
            continue
        norm = normalize_compare(tag)
        if not norm or norm in seen:
            continue
        if _is_noise_tag(tag, norm, t_cores, a_tokens, extra):
            continue
        seen.add(norm)
        result.append(tag)
    return result


def select_categories(
    raw_tags: Sequence[str],
    *,
    titles: Iterable[Optional[str]] = (),
    authors: Iterable[Optional[str]] = (),
    max_tags: int = 3,
    strategy: str = "smart",
    extra_noise: Iterable[str] = (),
) -> List[str]:
    """从豆瓣标签中选出用于创建目录的分类名。

    smart: 优先选择词表中像“分类”的标签（保持豆瓣原顺序），没有时回退到全部干净标签；
    top:   直接按豆瓣原顺序取前 N 个干净标签。
    选择过程中会去掉互相包含的重复分类（如同时出现“科幻”“科幻小说”“中国科幻”时只保留“科幻”）。
    """
    cleaned = clean_tags(raw_tags, titles=titles, authors=authors, extra_noise=extra_noise)
    if strategy == "top":
        ordered = cleaned
    else:
        preferred = [t for t in cleaned if is_category_like(t)]
        ordered = preferred if preferred else cleaned

    selected = []  # type: List[str]
    selected_norms = []  # type: List[str]
    for tag in ordered:
        if max_tags and len(selected) >= max_tags:
            break
        n = normalize_compare(tag)
        if any(n in sn or sn in n for sn in selected_norms):
            continue
        selected.append(tag)
        selected_norms.append(n)
    return selected


# ---------------------------------------------------------------------- 书名/作者匹配
def title_similarity(a: Optional[str], b: Optional[str]) -> float:
    na, nb = normalize_compare(a), normalize_compare(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    shorter, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(shorter) >= 2 and shorter in longer:
        contain_score = 0.86 + 0.12 * (len(shorter) / float(len(longer)))
        ratio = max(ratio, contain_score)
    return ratio


def author_similarity(book_author: Optional[str], cand_author: Optional[str]) -> Optional[float]:
    if not book_author or not cand_author:
        return None
    bt = author_tokens([book_author])
    ct = author_tokens([cand_author])
    if not bt or not ct:
        return None
    best = 0.0
    for x in bt:
        for y in ct:
            if x == y:
                score = 1.0
            elif len(x) >= 2 and len(y) >= 2 and (x in y or y in x):
                score = 0.92
            else:
                score = difflib.SequenceMatcher(None, x, y).ratio() * 0.9
            if score > best:
                best = score
    return best


def score_candidate(
    parsed_title: Optional[str],
    parsed_author: Optional[str],
    suggestion: Suggestion,
) -> Tuple[float, float, Optional[float]]:
    t_score = title_similarity(parsed_title, suggestion.title)
    if parsed_author and suggestion.author:
        a_score = author_similarity(parsed_author, suggestion.author)
    else:
        a_score = None
    if a_score is None:
        score = t_score
    else:
        score = 0.7 * t_score + 0.3 * a_score
    return score, t_score, a_score


def _too_long_containment(query: str, title: Optional[str]) -> bool:
    """查询词只是候选长标题的一小段时（如“华为基本法”），容易误配到无关长书名。"""
    qn, tn = normalize_compare(query), normalize_compare(title)
    if not qn or not tn:
        return False
    return qn in tn and len(tn) > 2 * len(qn) + 3


def rank_candidates(
    parsed_title: Optional[str],
    parsed_author: Optional[str],
    suggestions: Sequence[Suggestion],
    min_score: float,
    query: str = "",
) -> List[MatchInfo]:
    matches = []  # type: List[MatchInfo]
    for idx, suggestion in enumerate(suggestions):
        score, t_score, a_score = score_candidate(parsed_title, parsed_author, suggestion)
        if score + 1e-9 >= min_score:
            matches.append(MatchInfo(
                suggestion=suggestion,
                score=score,
                title_score=t_score,
                author_score=a_score,
                query=query,
                index=idx,
            ))
    matches.sort(key=lambda m: (-m.score, m.index))
    return matches


# ---------------------------------------------------------------------- 分类器
class Classifier:
    def __init__(
        self,
        client: DoubanClient,
        *,
        max_tags: int = 3,
        strategy: str = "smart",
        min_score: float = 0.72,
        max_tag_lookups: int = 2,
    ) -> None:
        self.client = client
        self.max_tags = int(max_tags)
        self.strategy = strategy if strategy in ("smart", "top") else "smart"
        self.min_score = float(min_score)
        self.max_tag_lookups = max(1, int(max_tag_lookups))

    def _find_matches(self, parsed: ParsedName) -> List[MatchInfo]:
        # (搜索词, 用于打分的书名, 用于打分的作者)
        queries = []  # type: List[Tuple[str, str, Optional[str]]]
        if parsed.title:
            queries.append((parsed.title, parsed.title, parsed.author))
        for q in build_search_queries(parsed):
            # 生成的候选词本身就是清理后的书名；不再使用可能解析错误的作者
            queries.append((q, q, None))

        all_matches = []  # type: List[MatchInfo]
        seen = set()  # type: Set[str]
        seen_queries = set()  # type: Set[Tuple[str, str]]
        for query, q_title, q_author in queries:
            q_key = (query, q_author or "")
            if q_key in seen_queries:
                continue
            seen_queries.add(q_key)
            suggestions = self.client.search(query)
            matches = rank_candidates(
                q_title, q_author, suggestions, self.min_score, query=query
            )
            found = False
            for m in matches:
                if _too_long_containment(q_title, m.suggestion.title):
                    continue
                sid = m.suggestion.subject_id
                if sid in seen:
                    continue
                seen.add(sid)
                all_matches.append(m)
                found = True
            if found:
                break
        all_matches.sort(key=lambda m: -m.score)
        return all_matches

    def _classify_subject(
        self,
        parsed: ParsedName,
        suggestion: Suggestion,
        score: float,
        t_score: float,
        a_score: Optional[float],
        query: str,
    ) -> Classification:
        tags = self.client.get_tags(suggestion.subject_id)
        categories = select_categories(
            tags,
            titles=[parsed.title, suggestion.title],
            authors=[parsed.author, suggestion.author],
            max_tags=self.max_tags,
            strategy=self.strategy,
        )
        match = MatchInfo(
            suggestion=suggestion,
            score=score,
            title_score=t_score,
            author_score=a_score,
            query=query,
        )
        display_title = suggestion.title or parsed.title or suggestion.subject_id
        if categories:
            who = (" / " + suggestion.author) if suggestion.author else ""
            return Classification(
                parsed=parsed,
                status="classified",
                match=match,
                tags=tags,
                categories=categories,
                message="匹配《%s》%s" % (display_title, who),
            )
        if tags:
            return Classification(
                parsed=parsed,
                status="untagged",
                match=match,
                tags=tags,
                categories=[],
                message="豆瓣条目有标签，但没有可用作分类的标签",
            )
        return Classification(
            parsed=parsed,
            status="untagged",
            match=match,
            tags=[],
            categories=[],
            message="豆瓣条目没有用户标签",
        )

    def classify(self, parsed: ParsedName) -> Classification:
        # 1) ISBN 精确查询
        if parsed.isbn:
            lookup = self.client.lookup_isbn(parsed.isbn)
            if lookup is not None:
                display_title = lookup.title or parsed.title
                suggestion = Suggestion(
                    subject_id=lookup.subject_id,
                    title=display_title,
                    author="",
                    url=SUBJECT_URL.format(sid=lookup.subject_id),
                )
                result = self._classify_subject(
                    parsed, suggestion, 1.0, 1.0, None, parsed.isbn
                )
                if result.status == "classified" or not parsed.title:
                    return result
                # 该版本没有可用标签时，继续用书名搜索其他版本

        # 2) 书名搜索
        if not parsed.title and not parsed.clean_stem:
            return Classification(
                parsed, "unmatched", message="无法从文件名解析出书名或 ISBN"
            )
        matches = self._find_matches(parsed)
        if not matches:
            return Classification(
                parsed,
                "unmatched",
                message="未在豆瓣找到足够相似的图书",
            )

        last_result = None  # type: Optional[Classification]
        for m in matches[: self.max_tag_lookups]:
            last_result = self._classify_subject(
                parsed,
                m.suggestion,
                m.score,
                m.title_score,
                m.author_score,
                m.query,
            )
            if last_result.status == "classified":
                return last_result
        if last_result is not None:
            return last_result
        return Classification(parsed, "unmatched", message="未在豆瓣找到足够相似的图书")
