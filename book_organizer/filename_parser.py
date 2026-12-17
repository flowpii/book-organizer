# -*- coding: utf-8 -*-
"""从电子书文件名中解析书名、作者、ISBN。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional, Tuple

from .models import ParsedName
from .textutil import (
    clean_author_name,
    is_nationality,
    strip_author_suffix,
    strip_nationality,
)
from .vocab import is_category_like

SUPPORTED_EXTENSIONS = (
    ".epub", ".mobi", ".azw3", ".azw", ".pdf", ".txt", ".djvu", ".chm",
    ".fb2", ".cbz", ".cbr", ".doc", ".docx", ".rtf", ".html", ".htm",
)

# 下载站 / 格式 / 版本等噪声关键词（出现在括号中时整个括号会被去掉）
_NOISE_KEYWORDS = (
    "z-lib", "zlib", "zlibrary", "libgen", "www.", "http://", "https://",
    ".com", ".org", ".net", ".cc", ".me", ".io", ".xyz", ".top", ".vip",
    "微信公众号", "公众号", "微信", "电子书", "电子版", "下载", "书阁", "书屋",
    "书库", "论坛", "整理", "精校", "校对", "完整版", "全本", "未删节", "高清",
    "扫描版", "文字版", "epub", "mobi", "azw3", "azw", "pdf", "txt", "kindle",
    "多看", "掌阅", "排版", "搬运", "共享", "资源",
)

_LEADING_URL_RE = re.compile(r"^(?:www\.[^\s\-–—_]+|https?://\S+)\s*[-–—_:]?\s*", re.I)
_LEADING_BRACKET_RE = re.compile(r"^[\[【(（]\s*([^\]】)）]+?)\s*[\]】)）]\s*")
_TRAILING_BRACKET_RE = re.compile(r"\s*[\[【(（]\s*([^\]】)）]+?)\s*[\]】)）]\s*$")
_TRAILING_NOISE_TOKEN_RE = re.compile(
    r"(?:[\s_\-–—]+(?:z[_\-\s]?lib(?:rary)?|libgen|精校版?|校对版?|完整版|全本|未删节|"
    r"高清|扫描版|文字版|epub|mobi|azw3|pdf|txt|kindle版?|副本))+$",
    re.I,
)

_ISBN13_RE = re.compile(r"(?<!\d)(97[89](?:[-\s]?\d){10})(?!\d)")
_ISBN10_RE = re.compile(r"(?<!\d)(\d(?:[-\s]?\d){8}[-\s]?[\dXx])(?!\d)")

_EDITION_MARKERS = (
    "版", "册", "卷", "全集", "文集", "选集", "合集", "套装", "插图", "彩图",
    "修订", "增订", "原书", "精装", "平装", "典藏", "纪念", "双语", "英文版",
    "中文版", "全本", "完整", "未删节", "导读", "解析", "习题", "答案", "注释",
    "注评", "今译", "白话", "上下", "上中下", "珍藏", "绝版",
)

# 这些字出现在“候选作者”中通常说明它是标题/副标题/版本说明而不是人名
_NAME_STOP_CHARS = set("从到之的与和及或上下中全第卷册版集选编注译解画图说传记")
_BAD_AUTHOR_END = set("史学说传记集册卷版部篇选编注译解画图全第")

_NOT_AUTHOR_WORDS = {
    "全集", "上册", "下册", "中册", "完结", "精校版", "完整版", "中文版", "英文版",
    "修订版", "新版", "典藏版", "纪念版", "套装", "全册", "未删节", "注释版", "插图版",
    "彩图版", "导读版", "英文原版", "中英文版", "双语版", "大结局", "番外", "续集",
    "增订版", "精装版", "平装版", "口袋版", "全本", "合集", "选集", "文集",
}

_CJK_RE = re.compile(r"[一-鿿]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_AUTHOR_MARKER_RE = re.compile(r"(?:编著|主编|编译|原著|著|编|译|绘)\s*$")

# 分隔符：en/em dash、前后有空格的连字符、汉字/数字之间的连字符、下划线
_SEP_RE = re.compile(
    r"\s*[–—]\s*"
    r"|\s+-\s+"
    r"|(?<=[一-鿿\d])\s*-\s*(?=[一-鿿])"
    r"|\s*_+\s*"
)


def _isbn13_valid(digits: str) -> bool:
    if len(digits) != 13 or not digits.isdigit():
        return False
    total = sum((1 if i % 2 == 0 else 3) * int(ch) for i, ch in enumerate(digits))
    return total % 10 == 0


def _isbn10_valid(digits: str) -> bool:
    if len(digits) != 10:
        return False
    total = 0
    for i, ch in enumerate(digits):
        if ch in "Xx":
            value = 10
        elif ch.isdigit():
            value = int(ch)
        else:
            return False
        total += (10 - i) * value
    return total % 11 == 0


def _find_isbn(text: str) -> Optional[Tuple[str, Tuple[int, int]]]:
    m = _ISBN13_RE.search(text)
    if m:
        digits = re.sub(r"[-\s]", "", m.group(1))
        if _isbn13_valid(digits):
            return digits, m.span(1)
    m = _ISBN10_RE.search(text)
    if m:
        digits = re.sub(r"[-\s]", "", m.group(1)).upper()
        if _isbn10_valid(digits):
            return digits, m.span(1)
    return None


def _bracket_is_noise(inner: str) -> bool:
    low = (inner or "").strip().lower()
    if not low:
        return False
    if re.fullmatch(r"\d{1,3}", low):
        return True
    if re.fullmatch(r"(?:副本|copy)(?:\s*\d+)?", low):
        return True
    if any(k in low for k in _NOISE_KEYWORDS):
        return True
    if re.search(r"(?:z-?lib|libgen|www\.|https?://|\.(?:com|org|net|cc|me|io|xyz|top|vip)\b)", low):
        return True
    return False


def _strip_noise(stem: str) -> str:
    s = stem.replace("　", " ")
    s = re.sub(r"\s+", " ", s).strip()
    for _ in range(30):
        changed = False
        s2 = _LEADING_URL_RE.sub("", s).strip()
        if s2 != s:
            s = s2
            changed = True
        m = _LEADING_BRACKET_RE.match(s)
        if m and _bracket_is_noise(m.group(1)):
            s = s[m.end():].strip()
            changed = True
        m = _TRAILING_BRACKET_RE.search(s)
        if m and _bracket_is_noise(m.group(1)):
            s = s[:m.start()].strip()
            changed = True
        s2 = _TRAILING_NOISE_TOKEN_RE.sub("", s).strip()
        if s2 != s:
            s = s2
            changed = True
        if not changed:
            break
    return s.strip(" \t-_–—|,，")


def _is_edition_like(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    if re.search(r"\d", s):
        return True
    if any(marker in s for marker in _EDITION_MARKERS):
        return True
    if s in ("上", "下", "中", "上中下", "全", "续"):
        return True
    return False


def _has_author_marker(text: str) -> bool:
    if not text:
        return False
    s = text.strip()
    _, nation = strip_nationality(s)
    if nation:
        return True
    return bool(_AUTHOR_MARKER_RE.search(s))


def _looks_title_like(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    if "：" in s or ":" in s:
        return True
    if "《" in s or "》" in s:
        return True
    if len(s) > 16 and _CJK_RE.search(s):
        return True
    if re.search(r"第\s*[0-9一二三四五六七八九十]+\s*[版册卷部季辑]", s):
        return True
    if re.match(r"^(?:The|A|An)\s+", s):
        return True
    for marker in ("全集", "文集", "选集", "合集", "套装", "指南", "入门", "教程",
                   "大全", "手册", "词典", "辞典", "演义", "物语", "那些事儿",
                   "简史", "通史", "全史", "宝典", "图谱", "图鉴", "百科"):
        if marker in s:
            return True
    return False


def _looks_like_author_text(text: str) -> bool:
    raw = (text or "").strip().strip(" \t-_–—|")
    if not raw:
        return False
    raw_no_nation, nation = strip_nationality(raw)
    has_marker = bool(nation) or bool(_AUTHOR_MARKER_RE.search(raw_no_nation))
    core = strip_author_suffix(raw_no_nation).strip().strip("[]()（）【】《》 \t,，、;；|")
    if not core or len(core) > 50:
        return False
    if _is_edition_like(core):
        return False
    if re.search(r"[：:。!！?？/\\]", core):
        return False
    if is_category_like(core):
        return False
    if re.fullmatch(r"[\d\s.\-]+", core):
        return False

    if _CJK_RE.search(core):
        letters = re.sub(r"[^一-鿿·]", "", core)
        if not letters:
            return False
        if has_marker:
            return len(letters) <= 20
        compact = letters.replace("·", "")
        if len(compact) < 2 or len(compact) > 8:
            return False
        if "·" in letters:
            return len(compact) <= 14
        if any(ch in _NAME_STOP_CHARS for ch in compact):
            return False
        if compact[-1] in _BAD_AUTHOR_END:
            return False
        if compact in _NOT_AUTHOR_WORDS:
            return False
        return True

    if _LATIN_RE.search(core):
        if has_marker:
            return True
        if _looks_title_like(core):
            return False
        words = [w for w in re.split(r"\s+", core) if w]
        if 2 <= len(words) <= 6:
            return all(w[0].isupper() or w[0].isdigit() or "." in w for w in words)
        return False
    return False


def _looks_like_cjk_author(text: str) -> bool:
    s = (text or "").strip()
    if not re.fullmatch(r"[一-鿿·]{2,8}", s):
        return False
    if s in _NOT_AUTHOR_WORDS or is_category_like(s):
        return False
    if s[-1] in _BAD_AUTHOR_END:
        return False
    if "·" not in s and any(ch in _NAME_STOP_CHARS for ch in s):
        return False
    return True


def _latin_word_count(text: str) -> int:
    s = (text or "").strip()
    if not _LATIN_RE.search(s) or _CJK_RE.search(s):
        return 0
    return len([w for w in re.split(r"\s+", s) if w])


def _orient_pair(left: str, right: str) -> Optional[Tuple[str, Optional[str]]]:
    """决定左右两段哪边是书名、哪边是作者。"""
    l_auth = _looks_like_author_text(left)
    r_auth = _looks_like_author_text(right)
    l_mark = _has_author_marker(left)
    r_mark = _has_author_marker(right)

    # 明确标记（国籍前缀 / “著译”等）优先
    if r_mark and not l_mark and r_auth:
        return left, clean_author_name(right)
    if l_mark and not r_mark and l_auth:
        return right, clean_author_name(left)

    # 只有一侧像作者：另一侧就是书名
    if r_auth and not l_auth:
        return left, clean_author_name(right)
    if l_auth and not r_auth:
        return right, clean_author_name(left)

    if l_auth and r_auth:
        lw, rw = _latin_word_count(left), _latin_word_count(right)
        if rw >= 2 and lw < 2:
            return left, clean_author_name(right)
        if lw >= 2 and rw < 2:
            return right, clean_author_name(left)
        if "·" in right and "·" not in left:
            return left, clean_author_name(right)
        if "·" in left and "·" not in right:
            return right, clean_author_name(left)
        return left, clean_author_name(right)
    return None


def _split_by_separator(text: str) -> Optional[Tuple[str, Optional[str]]]:
    matches = list(_SEP_RE.finditer(text))
    for m in reversed(matches):
        left = text[:m.start()].strip(" \t-_–—|,，")
        right = text[m.end():].strip(" \t-_–—|,，")
        if not left or not right:
            continue
        oriented = _orient_pair(left, right)
        if oriented:
            return oriented
    return None


def _split_author_title_pair_with_nation(rest: str) -> Optional[Tuple[str, Optional[str]]]:
    """处理 “[美] 作者 - 书名” 这种国籍前缀 + 分隔符的形式。"""
    matches = list(_SEP_RE.finditer(rest))
    for m in reversed(matches):
        left = rest[:m.start()].strip(" \t-_–—|,，")
        right = rest[m.end():].strip(" \t-_–—|,，")
        if not left or not right:
            continue
        if _looks_title_like(left) and not _looks_title_like(right) and _looks_like_author_text(right):
            return left, clean_author_name(right)
        # 有国籍前缀且用了分隔符时，约定是 “作者 - 书名”
        return right, clean_author_name(left)
    return None


def _split_title_author(text: str) -> Tuple[str, Optional[str]]:
    s = (text or "").strip().strip(" \t-_–—|,，")
    if not s:
        return "", None

    # 1) 《书名》作者
    m = re.match(r"^《([^》]+)》\s*(.*)$", s)
    if m:
        title = m.group(1).strip()
        rest = m.group(2).strip(" \t-_–—|,，")
        if not rest:
            return title, None
        if _looks_like_author_text(rest):
            return title, clean_author_name(rest)
        return (title + " " + rest).strip(), None

    # 2) 前置括号：[余华] 活着 / [美] 作者 - 书名
    m = re.match(r"^[\[【(（]\s*([^\]】)）]{1,40}?)\s*[\]】)）]\s*(.+)$", s)
    if m:
        prefix = m.group(1).strip()
        rest = m.group(2).strip()
        if is_nationality(prefix):
            pair = _split_author_title_pair_with_nation(rest)
            if pair:
                return pair
            return rest, None
        if _looks_like_author_text(prefix):
            return rest.strip(" \t-_–—|,，") or s, clean_author_name(prefix)

    # 3) 分隔符（取最后一个分隔符，兼容 “书名 - 副标题 - 作者”）
    pair = _split_by_separator(s)
    if pair:
        return pair

    # 3.5) “作者 著 书名” / “书名 作者 著”
    m = re.match(r"^(.+?)\s*(?:编著|主编|编译|著|译)\s*[：:\-–—_]?\s*(.+)$", s)
    if m and _looks_like_author_text(m.group(1)) and not _looks_title_like(m.group(1)):
        return m.group(2).strip(), clean_author_name(m.group(1))
    m = re.match(r"^(.+?)\s+([一-鿿·]{2,8})\s*(?:编著|主编|编译|著|译|编)$", s)
    if m and _looks_like_author_text(m.group(2)):
        return m.group(1).strip(), clean_author_name(m.group(2))

    # 4) 末尾括号中的作者：人类简史（尤瓦尔·赫拉利）
    m = re.match(r"^(.+?)\s*[（(]\s*([^（()）]{1,40}?)\s*[）)]\s*$", s)
    if m:
        inner = m.group(2).strip()
        if is_nationality(inner):
            return m.group(1).strip(), None
        if (not _is_edition_like(inner) and _looks_like_author_text(inner)):
            return m.group(1).strip(), clean_author_name(inner)

    # 5) 空格分隔的中文作者：三体 刘慈欣
    m = re.match(r"^(.+?)\s+([一-鿿·]{2,8})$", s)
    if m and _looks_like_cjk_author(m.group(2)):
        return m.group(1).strip(), m.group(2)

    return s, None


def parse_filename(filename: str) -> ParsedName:
    """解析文件名（可含路径，只取最后一段）。"""
    name = Path(str(filename)).name
    stem = Path(name).stem
    clean = _strip_noise(stem)

    isbn = None
    leftover = clean
    found = _find_isbn(clean)
    if found:
        isbn, (start, end) = found
        leftover = clean[:start] + " " + clean[end:]
        leftover = re.sub(r"[\[\(（【]\s*[\]\)）】]", " ", leftover)
        leftover = re.sub(r"\s+", " ", leftover).strip(" \t-_–—|,，")

    if leftover:
        title, author = _split_title_author(leftover)
    else:
        title, author = "", None

    clean_stem = leftover if isbn else clean
    return ParsedName(
        filename=name,
        stem=stem,
        clean_stem=clean_stem,
        title=title,
        author=author,
        isbn=isbn,
    )
