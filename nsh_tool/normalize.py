from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher


_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff"), None)
_CJK_OR_ALNUM = re.compile(r"[0-9a-zA-Z\u3400-\u4dbf\u4e00-\u9fff]+")
# OCR 偶尔把行首的图标读成带音符的拉丁字母（如“à 执鼎”），这里去掉这种前缀。
_ACCENT_PREFIX = re.compile(r"^[\u00c0-\u00ff\u0100-\u017f]+\s+")


def clean_text(value: object) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = text.translate(_ZERO_WIDTH)
    text = re.sub(r"[\r\n\t]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def display_name(value: object) -> str:
    """清理展示名，但保留玩家名里的符号和装饰。"""
    text = clean_text(value).strip(" ,，;；|")
    return _ACCENT_PREFIX.sub("", text) or text


def match_key(value: object) -> str:
    """仅保留文字和数字，消除空格、装饰符号、全半角差异后用于匹配。"""
    text = unicodedata.normalize("NFKC", display_name(value)).lower()
    key = "".join(_CJK_OR_ALNUM.findall(text))
    return key.strip("丶")


def fuzzy_score(left: object, right: object) -> float:
    a, b = match_key(left), match_key(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def parse_int(value: object) -> int | None:
    """解析截图/表格里的整数，兼容千分位、斜杠双值和常见 OCR 误读。"""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))

    text = clean_text(value)
    if "/" in text:
        text = text.split("/", 1)[0].strip()
    text = text.replace(",", "").replace("，", "")
    text = re.sub(r"(?<=\d)[Oo](?=\d|$)", "0", text)
    text = re.sub(r"(?<=\d)[lI](?=\d|$)", "1", text)
    text = text.replace("−", "-").replace("－", "-")
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return int(round(float(match.group(0))))
    except ValueError:
        return None


def parse_days_ago(value: object) -> int | None:
    match = re.search(r"(\d+)\s*天前", clean_text(value))
    return int(match.group(1)) if match else None


def normalize_school(value: object) -> str:
    text = match_key(value)
    aliases = {
        "素问": "素问",
        "铁衣": "铁衣",
        "神相": "神相",
        "九灵": "九灵",
        "龙吟": "龙吟",
        "血河": "血河",
        "碎梦": "碎梦",
        "玄机": "玄机",
        "沧澜": "沧澜",
        "潮光": "潮光",
        "鸿音": "鸿音",
    }
    return aliases.get(text, clean_text(value))


def is_online_text(value: object) -> bool:
    return "在线" in clean_text(value)


def is_missing(value: object) -> bool:
    """区分“0/False”与“没有值”。"""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def format_days_as_date(report_date: str, days_ago: int | None) -> str:
    if days_ago is None or not report_date:
        return ""
    from datetime import date, timedelta

    try:
        report = date.fromisoformat(report_date)
    except ValueError:
        return ""
    return (report - timedelta(days=days_ago)).isoformat()
