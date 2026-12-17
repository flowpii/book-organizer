# -*- coding: utf-8 -*-
"""从嘈杂的电子书文件名生成候选搜索词。

豆瓣搜索建议接口对完整长文件名（带版本、作者、出版社、简介等）往往返回空结果，
因此除了原始标题外，还会生成若干保守的清理版本：去掉书名号/括号说明、
拆出主标题、去掉序号前缀等，供分类器依次尝试。
"""
from __future__ import annotations

import re
from typing import List

from .filename_parser import _bracket_is_noise
from .models import ParsedName
from .textutil import is_nationality, normalize_compare, strip_nationality

_BOOK_BRACKET_RE = re.compile(r"《([^《》]{1,80})》")
_LEADING_BRACKET_RE = re.compile(r"^[\[【]\s*([^\]】]{1,60}?)\s*[\]】]\s*")
_LEADING_SERIAL_RE = re.compile(
    r"^\s*(?:[A-Za-z]{1,4}-\d{1,5}|\d{4}[-_]\d{1,2}|\d{1,2}\s*[.、_\-])\s*(?=[一-鿿《【])"
)
_LEADING_DIGITS_BEFORE_BOOK_RE = re.compile(r"^\s*\d{1,3}\s*(?=《)")
_AUTHOR_SEG_RE = re.compile(r"(?:编著|主编|编译|原著|著|译|绘)\s*$")
_NOISE_SEG_RE = re.compile(
    r"(?:第[一二三四五六七八九十百\d]+[版册卷部辑]|原书|修订版|增订版|典藏版|纪念版|插图版|"
    r"彩图版|双语版|全集|套装|全\d+[卷册]|共\d+[册卷]|出版社|出版|翻印|年版|年\d{1,2}月|"
    r"读书笔记|精校|高清|文字版|pdf|epub|mobi|kindle|中文版|英文版|入门版)", re.I
)
_COLON_RE = re.compile(r"[：:]")
_DASH_RE = re.compile(r"\s*(?:——|—|–| - |(?<=[一-鿿])\s*-\s*(?=[一-鿿]))\s*")


def _norm(text: str) -> str:
    return normalize_compare(text)


def _short_labely(text: str) -> bool:
    """末尾带有“某某版/出版社/卷册”等附加信息。"""
    t = (text or "").strip()
    if not t:
        return False
    if _NOISE_SEG_RE.search(t):
        return True
    if len(t) <= 6 and t.endswith("版"):
        return True
    return False


def _strip_balanced_groups(text: str) -> str:
    """去掉成对的括号说明；未闭合的括号从第一个左括号处截断。"""
    s = text
    for _ in range(6):
        s2 = re.sub(r"[（(【\[][^（()）【】\[\]]*[）)】\]]", " ", s)
        if s2 == s:
            break
        s = s2
    positions = [i for i in (s.find("（"), s.find("("), s.find("【"), s.find("[")) if i > 0]
    if positions:
        s = s[:min(positions)]
    return re.sub(r"\s+", " ", s).strip(" \t.-—–_|,，、;；")


def _looks_noise_bracket(inner: str) -> bool:
    t = (inner or "").strip()
    if not t or len(t) > 40:
        return True
    if is_nationality(t):
        return True
    if _bracket_is_noise(t):
        return True
    # 纯版本/格式说明，如 [V版]、[PDF版]
    if _NOISE_SEG_RE.fullmatch(t) or (len(t) <= 6 and t.endswith("版")):
        return True
    # [(德)黑格尔(著)] 这类作者+国籍说明
    if _AUTHOR_SEG_RE.search(t) or re.search(r"(?:著|译|编)\s*[)）]?\s*$", t):
        return True
    return False


def _leading_bracket_title(s: str) -> str:
    m = _LEADING_BRACKET_RE.match(s)
    if not m:
        return ""
    inner = m.group(1).strip()
    if _looks_noise_bracket(inner):
        return ""
    # 仅当方括号后紧跟分隔符/另一个方括号或结束时才视为书名；
    # “【批判性思维】学会提问”里的方括号只是分类标签。
    rest = s[m.end():].lstrip()
    if rest and rest[0] not in ".[（(【":
        return ""
    if "·" in inner and len(_norm(inner)) > 12:
        return ""
    return inner


def _book_bracket_titles(s: str) -> List[str]:
    out = []
    for m in _BOOK_BRACKET_RE.finditer(s):
        prefix = s[:m.start()].strip(" \t.-—–_|")
        # 只认位于开头（或仅跟作者/译者前缀）的书名号；
        # 忽略简介里的“继《思考，快与慢》后……”这类引用。
        if prefix and (len(prefix) > 12 or re.search(r"[（(，,；;。！!？?、]", prefix)):
            continue
        inner = _strip_balanced_groups(m.group(1).strip())
        if inner and not _looks_noise_bracket(inner):
            out.append(inner)
    return out


def _clean_filename(stem: str) -> str:
    s = str(stem or "").replace("　", " ").strip()
    # 反复去掉扩展名和 (1)(1) 之类的副本标记
    for _ in range(4):
        s2 = re.sub(r"(?i)\s*(?:\.(?:pdf|epub|mobi|azw3|azw|txt|djvu|chm|docx?)|\(\d+\))\s*$", "", s)
        s2 = s2.strip()
        if s2 == s:
            break
        s = s2
    s = _LEADING_SERIAL_RE.sub("", s)
    s = _LEADING_DIGITS_BEFORE_BOOK_RE.sub("", s)
    s, _ = strip_nationality(s)
    s = s.strip(" \t.-—–_|,，、;；")
    # 去掉开头的“（入门版）”等噪声括号
    for _ in range(3):
        m = re.match(r"^[（(【\[][^）)】\]]*[）)】\]]\s*", s)
        if not m:
            break
        if _looks_noise_bracket(m.group(0).strip(" （()）【】[]")):
            s = s[m.end():].strip()
        else:
            break
    return s.strip()


def _add_unique(out: List[str], text: str) -> None:
    x = re.sub(r"\s+", " ", (text or "")).strip(" \t.-—–_|,，、;；")
    if not x:
        return
    n = _norm(x)
    if len(n) < 2 or n.isdigit():
        return
    if any(_norm(y) == n for y in out):
        return
    out.append(x)


def _combine_plus_titles(src: str) -> List[str]:
    """“非暴力沟通+非暴力实践手册” -> 合并为“非暴力沟通实践手册”。"""
    if "+" not in src and "＋" not in src:
        return []
    parts = [p.strip() for p in re.split(r"[+＋]", src) if p.strip()]
    if len(parts) < 2:
        return []
    result = []
    first, second = parts[0], parts[1]
    # 找公共前缀，把第二段的前缀补全为完整书名（如 非暴力 -> 非暴力沟通）
    common = 0
    while common < min(len(first), len(second)) and first[common] == second[common]:
        common += 1
    if 0 < common < len(second):
        result.append(first + second[common:])
    result.extend(parts)
    return result


def _space_variants(src: str) -> List[str]:
    """处理空格分隔的作者/版次/出版社等附加信息。"""
    segs = [x for x in re.split(r"\s+", src.strip()) if x]
    if len(segs) < 2:
        return []
    result = []
    # “马克思 1844年经济学-哲学手稿 1979年出版”：首段是短人名，第二段以数字开头，
    # 第二段本身才是书名，优先尝试。
    if len(_norm(segs[0])) <= 4 and re.match(r"^\d", segs[1]):
        result.append(segs[1])
        rest = [x for x in segs[1:] if not _NOISE_SEG_RE.search(x)]
        if len(rest) > 1:
            result.append(" ".join(rest))
    kept = []
    for seg in segs:
        if _AUTHOR_SEG_RE.search(seg) or _NOISE_SEG_RE.search(seg) or _short_labely(seg):
            break
        kept.append(seg)
    if kept and len(kept) < len(segs):
        result.append(" ".join(kept))
    result.append(segs[0])
    return result


def _dash_parts(src: str) -> List[str]:
    parts = [p.strip() for p in _DASH_RE.split(src) if p.strip()]
    # “作者-书名” 形式（如“房龙-宽容”）：短的在前一段时优先试后一段
    if (len(parts) == 2 and len(parts[1]) >= 2
            and 1 <= len(_norm(parts[0])) <= 4 and len(_norm(parts[0])) <= len(_norm(parts[1]))):
        parts = [parts[1], parts[0]]
    return parts


def _emit_piece(piece: str, out: List[str], queue: List[str]) -> None:
    """按顺序输出一个标题片段的候选词，并把拆出的子片段加入待处理队列。"""
    for cand in _combine_plus_titles(piece):
        _add_unique(out, cand)
    if _DASH_RE.search(piece):
        for part in _dash_parts(piece):
            _add_unique(out, part)
            queue.append(part)
    else:
        _add_unique(out, piece)
        queue.append(piece)


def _variants_from_text(s: str, out: List[str]) -> None:
    # 去掉外层书名号后再处理
    base = s.strip()
    base = re.sub(r"《([^《》]*)》", r"\1", base)
    base = _strip_balanced_groups(base)
    base = base.strip("《》 \t.-—–_|,，、;；")
    base = re.sub(r"_\s*\d{4,}\b.*$", "", base)
    base = re.sub(r"[_]+", " ", base)
    base = re.sub(r"\s+", " ", base).strip(" \t.-—–_|,，、;；")
    _add_unique(out, base)

    # 1) 空格分隔的附加信息优先（如 “书名 第五版 出版社”）
    for cand in _space_variants(base):
        _add_unique(out, cand)

    # 2) 冒号拆分；否则按破折号拆分
    queue: List[str] = []
    if _COLON_RE.search(base):
        parts = [p.strip() for p in _COLON_RE.split(base) if p.strip()]
        # 短前缀 + 长副标题时（如“本质：贝佐斯…”）优先试副标题
        suffix_first = (len(parts) == 2 and len(_norm(parts[0])) <= 3
                        and len(_norm(parts[1])) >= 5)
        ordered = [parts[1], parts[0]] if suffix_first else parts
        for p in ordered:
            if suffix_first and p is parts[1]:
                # 副标题后常跟作者名，先取空格前的部分
                for cand in _space_variants(p):
                    _add_unique(out, cand)
            _emit_piece(p, out, queue)
    else:
        _emit_piece(base, out, queue)

    # 3) 对冒号/破折号拆出的片段再做空格、逗号、点号处理
    sources = [base] + [x for x in queue if x != base]
    for src in sources:
        for cand in _space_variants(src):
            _add_unique(out, cand)

    # 4) 中文逗号/分号前的主句
    for src in sources:
        if "，" in src:
            _add_unique(out, src.split("，", 1)[0])
        if "；" in src:
            _add_unique(out, src.split("；", 1)[0])

    # 5) 点号分隔的 “作者.书名.出版社” / “书名.作者.版次”
    for src in sources:
        if "." in src and not re.search(r"\d\.\d", src):
            segs = [x.strip() for x in src.split(".") if x.strip()]
            if len(segs) >= 2:
                if len(segs) >= 3 and _short_labely(segs[-1]):
                    _add_unique(out, segs[1])
                    _add_unique(out, segs[0])
                else:
                    _add_unique(out, segs[0])
                    if len(_norm(segs[-1])) <= 12 and not _short_labely(segs[-1]):
                        _add_unique(out, segs[-1])

    # 6) 去掉 “帛书版”“珍藏版” 等前缀修饰后再试
    for src in list(out):
        m = re.match(r"^([一-鿿]{1,4})版(.{2,})$", src)
        if m:
            _add_unique(out, m.group(2))

    # 7) 末尾多出的单个拉丁字母（竞争战略r）
    for src in list(out):
        m = re.match(r"^([一-鿿][^a-zA-Z]*)[a-zA-Z]$", src)
        if m:
            _add_unique(out, m.group(1))

    # 8) 开头多出的数字编号（20极简法则 -> 极简法则）
    for src in list(out):
        m = re.match(r"^\d{1,3}([一-鿿].{2,})$", src)
        if m and m.group(1)[0] not in "种个条本部册卷页年月日天岁人次倍分秒":
            _add_unique(out, m.group(1))


def build_search_queries(parsed: ParsedName) -> List[str]:
    """按优先级返回去重后的候选搜索词。"""
    out: List[str] = []
    stem = parsed.stem or parsed.filename
    cleaned_stem = _clean_filename(stem)

    # 1) 书名号 / 前置方括号中明确的书名最可靠
    for cand in _book_bracket_titles(cleaned_stem):
        _add_unique(out, cand)
    leading = _leading_bracket_title(cleaned_stem)
    if leading:
        _add_unique(out, leading)

    # 2) 清理后的完整文件名及其派生（冒号/空格/点号拆分等）
    _variants_from_text(cleaned_stem, out)

    # 3) 解析器结果（放在后面；若明显是噪声则跳过）
    title = (parsed.title or "").strip()
    if title and not _short_labely(title) and not _AUTHOR_SEG_RE.search(title):
        _add_unique(out, title)
        _variants_from_text(title, out)
    if parsed.clean_stem and parsed.clean_stem not in (title, stem):
        _variants_from_text(_clean_filename(parsed.clean_stem), out)
    return out[:10]
