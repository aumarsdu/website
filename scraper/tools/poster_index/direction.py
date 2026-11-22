"""细分方向打标（需求 细分方向标签 §4 + §8 决议 D1-D8）。

纯标准库；词表来自 direction_taxonomy.json（数组顺序即优先级，D6）。
判定次序：override → 原始标签 → 整标题 → 语料前200字（词频，D5）。
缩写佐证（D4）：某方向命中全为 abbrev 型时，需同文本存在任一非 abbrev 关键词
或该缩写出现 ≥2 次，否则该方向命中作废。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .common import OUTPUT_DIR

TAXONOMY_PATH = Path(__file__).resolve().parent / "direction_taxonomy.json"
DIRECTION_OVERRIDES_PATH = OUTPUT_DIR / "direction_overrides.json"
CORPUS_HEAD = 200
MIN_CORPUS_HITS = 2
# 已获准的自动标签映射：ESG 为 D5；其余 21 条为军亮 2026-11-13 确认
# （20261113_24标签方向映射_确认表_v1.md）。表外标签仍由 merge-release 隔离待确认。
APPROVED_LABEL_MAP = {
    "ESG": "管理与商业分析",
    "传感和交互技术": "计算机科学与软件",
    "慢性病": "生物医学与健康",
    "传播与媒介研究": "传媒与数字媒体",
    "体育科学": "数据科学与统计",
    "国际经济与贸易": "经济学",
    "食品科学与工程": "生物医学与健康",
    "地理学": "能源环境与地球科学",
    "学习科学": "教育与语言学",
    "运动生理学": "生物医学与健康",
    "短片拍摄": "艺术与设计",
    "中国古文化": "文学历史与哲学",
    "中企资本出海": "金融与投资",
    "动物学": "生命科学与神经科学",
    "水域生态系统研究": "能源环境与地球科学",
    "全球失衡": "经济学",
    "运动生理学理论与实践": "生物医学与健康",
    "运动人体科学研究": "生物医学与健康",
    "资本市场定价": "金融与投资",
    "智慧城市与交通": "计算机科学与软件",
    "政治科学方向---（亚裔美国人）种族视角下的政治研究": "社会学与公共政策",
    "牛津大学英文系博士": "文学历史与哲学",
}


@lru_cache(maxsize=1)
def load_taxonomy() -> dict[str, Any]:
    return json.loads(TAXONOMY_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _compiled() -> list[dict[str, Any]]:
    """预编译关键词匹配器；保留词表顺序（D6）。"""
    out = []
    for entry in load_taxonomy()["directions"]:
        matchers = []
        for kw in entry["keywords"]:
            if isinstance(kw, dict):
                matchers.append((kw["kw"], True))
            else:
                matchers.append((kw, False))
        out.append({"subject": entry["subject"], "direction": entry["direction"], "matchers": matchers})
    return out


def allowed_directions() -> tuple[str, ...]:
    tax = load_taxonomy()
    return tuple(d["direction"] for d in tax["directions"]) + tuple(tax["reserved"])


@lru_cache(maxsize=1)
def _allowed_set() -> frozenset[str]:
    return frozenset(allowed_directions())


def direction_subject(direction: str) -> str:
    for entry in _compiled():
        if entry["direction"] == direction:
            return entry["subject"]
    return "其他"  # 保留值（职业与实习/待确认）→ 其他（D7）


def _kw_pattern(kw: str) -> re.Pattern[str]:
    if re.fullmatch(r"[A-Za-z0-9]+", kw):
        return re.compile(rf"(?<![A-Za-z0-9]){re.escape(kw)}(?![A-Za-z0-9])", re.IGNORECASE)
    return re.compile(re.escape(kw))


def _hits_in_text(text: str) -> list[dict[str, Any]]:
    """返回按词表顺序排列的有效方向命中（含 D4 佐证过滤与命中次数）。"""
    if not text:
        return []
    has_non_abbrev_word = False
    counts_by_kw: dict[tuple[str, str], int] = {}
    for entry in _compiled():
        for kw, is_abbrev in entry["matchers"]:
            n = len(_kw_pattern(kw).findall(text))
            if n:
                counts_by_kw[(entry["direction"], kw)] = n
                if not is_abbrev:
                    has_non_abbrev_word = True
    hits = []
    for entry in _compiled():
        kws = []
        valid = False
        for kw, is_abbrev in entry["matchers"]:
            n = counts_by_kw.get((entry["direction"], kw), 0)
            if not n:
                continue
            kws.append(kw)
            if not is_abbrev:
                valid = True
            elif n >= 2:
                valid = True  # 缩写自身出现≥2次
        if kws and not valid and has_non_abbrev_word:
            valid = True  # 文本内存在任一非 abbrev 关键词（任意方向）作佐证（D4）
        if valid:
            hits.append({"direction": entry["direction"], "keywords": kws,
                         "freq": sum(counts_by_kw[(entry["direction"], k)] for k in kws)})
    return hits


def strip_prefix(title: str) -> str:
    tax = load_taxonomy()
    t = (title or "").strip()
    for pat in tax.get("prefix_patterns", []):
        t = re.sub(pat, "", t).strip()
    for prefix in tax.get("prefixes", []):
        if t.startswith(prefix):
            t = t[len(prefix):].strip()
    # 「大学名 + 空格」开头的 RA 项目（§4.1）
    t = re.sub(r"^[A-Za-z\s·]{4,40}\s+[A-Za-z][A-Za-z\s&·]{2,30}(?=[\u4e00-\u9fff])", "", t, count=1).strip()
    return t


def raw_label(title: str) -> str | None:
    tax = load_taxonomy()
    stripped = strip_prefix(title)
    seg = re.split(r"[：:]", stripped, 1)[0].strip()
    for suffix in sorted(tax.get("label_suffixes", []), key=len, reverse=True):
        if seg.endswith(suffix):
            seg = seg[: -len(suffix)].strip()
    if 1 <= len(seg) <= 30 and re.search(r"[\u4e00-\u9fffA-Za-z]", seg):
        return seg
    return None


def load_direction_overrides() -> dict[str, str]:
    if not DIRECTION_OVERRIDES_PATH.exists():
        return {}
    data = json.loads(DIRECTION_OVERRIDES_PATH.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("overrides"), dict):
        data = data["overrides"]
    if not isinstance(data, dict):
        raise ValueError("direction_overrides.json 必须是映射对象")
    validate_overrides(data)
    return data


def validate_overrides(overrides: dict[str, str]) -> None:
    invalid_keys = [key for key in overrides if not isinstance(key, str) or
                    not re.fullmatch(r"[^:\s]+:[^:\s]+", key)]
    if invalid_keys:
        raise ValueError(f"方向覆盖只接受 <供应商>:<recordId>，无效/裸标签键: {invalid_keys}")
    for key, value in overrides.items():
        if not isinstance(value, str) or value not in _allowed_set() or value == "待确认":
            raise ValueError(f"无效方向覆盖: {key}")


def validate_label_map(label_map: dict[str, str] | None = None) -> None:
    """标签映射的值必须是受控词表内的正式方向，不得为「待确认」。"""
    label_map = APPROVED_LABEL_MAP if label_map is None else label_map
    invalid = [label for label, value in label_map.items()
               if not isinstance(label, str) or not label.strip() or
               not isinstance(value, str) or value not in _allowed_set() or value == "待确认"]
    if invalid:
        raise ValueError(f"无效标签映射: {invalid}")


def explicit_direction(override_key: str | None, label: str | None,
                       overrides: dict[str, str]) -> str | None:
    validate_overrides(overrides)
    validate_label_map()
    if override_key is not None and override_key in overrides:
        return overrides[override_key]
    return APPROVED_LABEL_MAP.get(label)


def explicit_source(override_key: str | None, overrides: dict[str, str]) -> str:
    return "override" if override_key in overrides else "approved_label_map"


def label_is_mapped(label: str | None) -> bool:
    """Only the label itself can establish an automatic label mapping."""
    return bool(label and _hits_in_text(label))


def classify(
    title: str,
    *,
    corpus: str = "",
    override_key: str | None = None,
    overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    """返回 {direction, directionSecondary, directionBasis, subject}。"""
    overrides = overrides if overrides is not None else load_direction_overrides()
    label = raw_label(title)
    stripped = strip_prefix(title)

    def basis(source: str, keyword: str | None, hits: list[dict[str, Any]]) -> dict[str, Any]:
        main = hits[0]
        secondary = hits[1]["direction"] if len(hits) > 1 else None
        return {
            "direction": main["direction"],
            "directionSecondary": secondary,
            "directionBasis": {"source": source, "keyword": keyword or (main["keywords"] or [None])[0], "rawLabel": label},
            "subject": direction_subject(main["direction"]),
        }

    d = explicit_direction(override_key, label, overrides)
    if d:
        return {"direction": d, "directionSecondary": None,
                "directionBasis": {"source": explicit_source(override_key, overrides), "keyword": None, "rawLabel": label},
                "subject": direction_subject(d)}

    # 佐证与命中统一在标题文本内判定（避免标签拼接导致缩写双计，D4）
    title_hits = _hits_in_text(stripped)

    # 第 1 步：原始标签命中（方向的关键词出现在标签里）
    if label:
        label_only = [h for h in title_hits if any(_kw_pattern(k).search(label) for k in h["keywords"])]
        if label_only:
            kw = next(k for h in label_only for k in h["keywords"] if _kw_pattern(k).search(label))
            return basis("label", kw, label_only)
        # W1: 未映射标签不得靠标题或正文猜方向，保留给人工确认。
        return {"direction": "待确认", "directionSecondary": None,
                "directionBasis": {"source": "label", "keyword": None, "rawLabel": label},
                "subject": "其他"}

    # 第 2 步：整条标题
    if title_hits:
        return basis("title", None, title_hits)

    # 第 3 步：语料前 200 字，词频最高（平票按行序），总命中≥2（D5）
    head = (corpus or "")[:CORPUS_HEAD]
    hits = _hits_in_text(head)
    if hits and sum(h["freq"] for h in hits) >= MIN_CORPUS_HITS:
        ranked = sorted(hits, key=lambda h: -h["freq"])
        main = ranked[0]
        secondary = ranked[1]["direction"] if len(ranked) > 1 else None
        return {"direction": main["direction"], "directionSecondary": secondary,
                "directionBasis": {"source": "corpus", "keyword": main["keywords"][0], "rawLabel": label},
                "subject": direction_subject(main["direction"])}

    return {"direction": "待确认", "directionSecondary": None,
            "directionBasis": {"source": "corpus", "keyword": None, "rawLabel": label},
            "subject": "其他"}


def summarize(items: list[dict[str, Any]], *, today: str | None = None) -> dict[str, Any]:
    """报告四件套（§5）：方向分布(含可报名)、待确认清单、依据来源分布、标签映射表。"""
    from datetime import date as _date

    today = today or _date.today().isoformat()
    dist: dict[str, dict[str, int]] = {}
    pending: list[dict[str, str]] = []
    basis_sources: dict[str, int] = {}
    label_map: dict[str, dict[str, Any]] = {}
    for item in items:
        direction = item["direction"]
        slot = dist.setdefault(direction, {"courses": 0, "open": 0})
        slot["courses"] += 1
        begins = item.get("schoolBegins")
        if begins and begins > today:
            slot["open"] += 1
        src = (item.get("directionBasis") or {}).get("source") or "?"
        basis_sources[src] = basis_sources.get(src, 0) + 1
        label = (item.get("directionBasis") or {}).get("rawLabel")
        if label:
            entry = label_map.setdefault(label, {"direction": direction, "count": 0})
            entry["count"] += 1
        if direction == "待确认":
            pending.append({"recordId": item.get("recordId"), "title": item.get("title"),
                            "rawLabel": label or ""})
    return {
        "direction_distribution": dist,
        "direction_pending_review": pending,
        "direction_basis_sources": basis_sources,
        "direction_label_mapping": label_map,
    }
