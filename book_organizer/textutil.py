# -*- coding: utf-8 -*-
"""文本归一化 / 作者名处理等共享工具。"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional, Tuple

# 常见国籍/地区标记（出现在作者名前的方括号或圆括号中）
NATION_NAMES = {
    "中", "中国", "美", "美国", "英", "英国", "法", "法国", "德", "德国",
    "俄", "俄国", "俄罗斯", "苏联", "苏", "日", "日本", "韩", "韩国", "朝", "朝鲜",
    "意", "意大利", "西", "西班牙", "葡", "葡萄牙", "加", "加拿大", "澳", "澳大利亚",
    "新", "新西兰", "以", "以色列", "印", "印度", "巴", "巴西", "阿根廷", "墨", "墨西哥",
    "智", "智利", "秘", "秘鲁", "哥伦比亚", "委内瑞拉", "古", "古巴",
    "瑞", "瑞典", "瑞士", "挪", "挪威", "丹", "丹麦", "芬", "芬兰", "冰岛",
    "荷", "荷兰", "比", "比利时", "卢森堡", "奥", "奥地利", "波", "波兰",
    "捷", "捷克", "斯洛伐克", "匈", "匈牙利", "罗马尼亚", "保", "保加利亚",
    "塞尔维亚", "克罗地亚", "斯洛文尼亚", "希", "希腊", "土", "土耳其",
    "埃", "埃及", "南", "南非", "尼日利亚", "肯尼亚", "摩洛哥", "突尼斯",
    "阿尔及利亚", "伊", "伊朗", "伊拉克", "叙利亚", "黎巴嫩", "约旦",
    "巴勒斯坦", "沙特", "沙特阿拉伯", "阿联酋", "卡塔尔", "科威特",
    "泰", "泰国", "越", "越南", "老挝", "柬埔寨", "缅甸", "马", "马来西亚",
    "新加坡", "印尼", "印度尼西亚", "菲", "菲律宾", "文莱", "蒙古",
    "哈萨克斯坦", "乌兹别克斯坦", "巴基斯坦", "孟加拉国", "斯里兰卡",
    "尼泊尔", "阿富汗", "格鲁吉亚", "亚美尼亚", "阿塞拜疆", "乌克兰",
    "白俄罗斯", "立陶宛", "拉脱维亚", "爱沙尼亚", "摩尔多瓦", "阿尔巴尼亚",
    "波黑", "黑山", "北马其顿", "塞浦路斯", "马耳他", "摩纳哥", "安道尔",
    "列支敦士登", "圣马力诺", "梵蒂冈", "香港", "台湾", "澳门", "中国香港",
    "中国台湾", "中国澳门", "英属", "法属", "美籍", "英籍", "法籍", "德籍",
    "华裔", "德裔", "犹太", "古罗马", "古希腊", "古埃及", "古印度", "阿拉伯",
    "波斯", "奥斯曼", "拜占庭", "欧洲", "亚洲", "美洲", "非洲", "拉美",
    "拉丁美洲", "北欧", "西欧", "东欧", "中欧", "南欧", "中亚", "东亚",
    "南亚", "东南亚", "中东", "西方", "欧美", "国外", "海外",
}

_NATION_PREFIX_RE = re.compile(
    r"^\s*[\[\(（【]\s*([^\]\)）】]{1,15})\s*[\]\)）】]\s*"
)

# 作者名常见后缀
_AUTHOR_SUFFIX_RE = re.compile(
    r"\s*(?:编著|主编|编译|原著|著|编|译|绘|等)\s*$"
)


def normalize_compare(text: Optional[str]) -> str:
    """用于比较的归一化：NFKC + 小写 + 仅保留字母/数字/汉字。"""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    return "".join(ch for ch in s if ch.isalnum())


def is_nationality(text: Optional[str]) -> bool:
    if not text:
        return False
    core = str(text).strip().strip("[]()（）【】").strip()
    core = re.sub(r"(?:籍|裔)$", "", core)
    return bool(core) and core in NATION_NAMES


def strip_nationality(text: Optional[str]) -> Tuple[str, Optional[str]]:
    """去掉开头的国籍标记，返回 (剩余文本, 国籍或 None)。"""
    if not text:
        return "", None
    s = str(text).strip()
    m = _NATION_PREFIX_RE.match(s)
    if m and is_nationality(m.group(1)):
        return s[m.end():].strip(), m.group(1).strip()
    return s, None


def strip_author_suffix(text: Optional[str]) -> str:
    if not text:
        return ""
    s = str(text).strip()
    # 反复剥离，处理“著 译”之类
    for _ in range(3):
        new = _AUTHOR_SUFFIX_RE.sub("", s).strip()
        if new == s:
            break
        s = new
    return s


def clean_author_name(text: Optional[str]) -> Optional[str]:
    """清理提取出的作者名：去国籍标记、去“著/译”等后缀。"""
    if not text:
        return None
    s = str(text).strip().strip("[]()（）【】《》 \t-_–—|")
    s, _ = strip_nationality(s)
    s = strip_author_suffix(s)
    s = s.strip("[]()（）【】《》 \t-_–—|,，、;；")
    if not s:
        return None
    return s
