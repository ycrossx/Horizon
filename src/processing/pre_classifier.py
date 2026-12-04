"""入 AI 前的本地确定性预分类器（金融 / 前沿科技 / 全球政治）。

用于在抓取合并后、送入 ContentAnalyzer 之前完成内容归类，
将 item.profile 固定为单一明确的 Profile ID，从而彻底省去 AI 分类调用。
"""

from collections import Counter
import re
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from ..models import ClassificationResult, ContentItem, ProcessingResult
from .profiles import ProfileRegistry

# 三大核心方向的本地关键词规则（全部小写匹配）
_DOMAIN_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "finance-news": (
        "finance", "financial", "economy", "economic", "market", "markets",
        "stock", "stocks", "equities", "bond", "bonds", "treasury", "yield",
        "fed", "federal reserve", "ecb", "central bank", "interest rate",
        "rate cut", "rate hike", "inflation", "cpi", "gdp", "recession",
        "earnings", "revenue", "ipo", "merger", "acquisition", "m&a",
        "valuation", "sec", "currency", "forex", "tariff", "commodity",
        "oil price", "gold", "crypto", "etf", "hedge fund", "banking",
        "金融", "财经", "经济", "股市", "美股", "港股", "A股", "债券",
        "央行", "美联储", "欧洲央行", "利率", "降息", "加息", "通胀",
        "财报", "营收", "并购", "估值", "汇率", "大宗商品", "关税",
    ),
    "politics-news": (
        "politics", "political", "geopolitics", "geopolitical", "diplomacy",
        "diplomatic", "election", "elections", "vote", "parliament", "congress",
        "senate", "president", "prime minister", "summit", "treaty", "sanction",
        "sanctions", "ceasefire", "conflict", "war", "military", "defense",
        "nato", "un", "united nations", "eu", "european union", "foreign policy",
        "legislation", "constitutional", "supreme court", "export control",
        "政治", "地缘政治", "外交", "选举", "大选", "议会", "国会",
        "峰会", "条约", "制裁", "停火", "冲突", "国防", "联合国",
        "欧盟", "外交政策", "立法", "出口管制", "政局",
    ),
    "tech-news": (
        "tech", "technology", "ai", "artificial intelligence", "llm", "machine learning",
        "deep learning", "neural", "model", "gpu", "cpu", "chip", "semiconductor",
        "tsmc", "nvidia", "quantum", "robotics", "robot", "biotech", "crispr",
        "aerospace", "space", "fusion", "energy", "open source", "github",
        "linux", "kernel", "software", "hardware", "compiler", "rust",
        "cybersecurity", "vulnerability", "zero-day", "api", "cloud",
        "科技", "前沿科技", "人工智能", "大模型", "机器学习", "芯片",
        "半导体", "量子计算", "机器人", "生物科技", "航天", "开源", "网络安全",
    ),
}

# category 字段到三大方向的直接映射
_CATEGORY_TO_PROFILE: Dict[str, str] = {
    "finance": "finance-news",
    "economy": "finance-news",
    "equities": "finance-news",
    "macro": "finance-news",
    "markets": "finance-news",
    "politics": "politics-news",
    "geopolitics": "politics-news",
    "world": "politics-news",
    "policy": "politics-news",
    "tech": "tech-news",
    "technology": "tech-news",
    "science": "tech-news",
    "ai": "tech-news",
    "ai-ml": "tech-news",
    "ai-news": "tech-news",
    "ai-tools": "tech-news",
    "ai-labs": "tech-news",
    "ai-agents": "tech-news",
    "oss": "tech-news",
    "hardware": "tech-news",
    "security": "tech-news",
}


def _count_keyword_hits(text: str, keywords: Iterable[str]) -> int:
    """统计文本命中的关键词数量，短 ASCII 词按词边界匹配。"""
    hits = 0
    for kw in keywords:
        if kw.isascii() and kw.isalpha() and len(kw) <= 3:
            if re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text):
                hits += 1
        elif kw in text:
            hits += 1
    return hits


def _classify_by_rules(
    item: ContentItem,
    candidates: Sequence[str],
    default_profile: str,
) -> Tuple[str, str]:
    """基于来源 category 与文本关键词在本地确定归类。"""
    raw_category = str(item.metadata.get("category") or "").strip().lower()
    mapped = _CATEGORY_TO_PROFILE.get(raw_category)
    if mapped and mapped in candidates:
        return mapped, f"Pre-classified from source category '{raw_category}'"

    text = f"{item.title} {(item.content or '')[:1000]}".lower()
    best_profile: Optional[str] = None
    best_score = 0
    for profile_id in candidates:
        keywords = _DOMAIN_KEYWORDS.get(profile_id, ())
        if not keywords:
            continue
        score = _count_keyword_hits(text, keywords)
        if score > best_score:
            best_score = score
            best_profile = profile_id

    if best_profile is not None:
        return best_profile, f"Pre-classified by local keyword rules ({best_score} hits)"

    fallback = default_profile if default_profile in candidates else candidates[0]
    return fallback, f"Pre-classified using fallback profile '{fallback}'"


def pre_classify_items(
    items: Sequence[ContentItem],
    profiles: ProfileRegistry,
) -> Dict[str, int]:
    """在送入 AI 分析前，对所有条目完成本地确定性归类并返回各分类数量。"""
    counts: Counter[str] = Counter()
    available_ids = profiles.ids
    default_domains: List[str] = [
        pid
        for pid in ("finance-news", "tech-news", "politics-news")
        if pid in available_ids
    ]
    if not default_domains:
        default_domains = [profiles.default_profile]

    for item in items:
        requested = item.profile
        if isinstance(requested, str):
            requested_id = requested.strip()
            if requested_id and requested_id != "auto":
                resolved = profiles.get(requested_id)
                resolved_id = resolved.id
                reason = "Pre-classified from explicit source profile"
            else:
                resolved_id, reason = _classify_by_rules(
                    item, default_domains, profiles.default_profile
                )
        elif isinstance(requested, list) and requested:
            candidates = [pid.strip() for pid in requested if pid.strip() in available_ids]
            if not candidates:
                candidates = default_domains
            resolved_id, reason = _classify_by_rules(
                item, candidates, profiles.default_profile
            )
        else:
            resolved_id, reason = _classify_by_rules(
                item, default_domains, profiles.default_profile
            )

        # 固定为单一明确 Profile，确保后续 ContentClassifier.resolve 跳过 AI 分类
        item.profile = resolved_id
        if item.processing is None:
            item.processing = ProcessingResult(
                classification=ClassificationResult(
                    profile=resolved_id,
                    method="source_override",
                    reason=reason,
                )
            )
        counts[resolved_id] += 1

    return dict(counts)
