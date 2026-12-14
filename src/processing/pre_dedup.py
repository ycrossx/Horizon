"""入 AI 前的轻量本地标题相似度去重。

用于在送入 ContentAnalyzer 之前合并不同 URL 报道同一事件的条目，
同组内优先保留正文最完整的一条，减少重复 AI 打分调用。
"""

import re
from typing import Dict, List, Sequence, Set, Tuple

from ..models import ContentItem

_STOPWORDS = frozenset(
    {
        "about",
        "after",
        "amid",
        "because",
        "before",
        "between",
        "could",
        "first",
        "from",
        "have",
        "into",
        "more",
        "over",
        "report",
        "says",
        "should",
        "since",
        "still",
        "than",
        "that",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "under",
        "what",
        "when",
        "where",
        "which",
        "while",
        "will",
        "with",
        "would",
        "your",
    }
)

_EN_TOKEN_RE = re.compile(r"[a-z0-9]{4,}")
_ZH_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")


def _title_tokens(title: str) -> Set[str]:
    """提取用于局部去重的英文核心词与中文 2-gram。"""
    lowered = title.lower()
    tokens: Set[str] = {
        word for word in _EN_TOKEN_RE.findall(lowered) if word not in _STOPWORDS
    }
    for run in _ZH_RUN_RE.findall(lowered):
        if len(run) == 2:
            tokens.add(run)
        else:
            for idx in range(len(run) - 1):
                tokens.add(run[idx : idx + 2])
    return tokens


def _profile_bucket(item: ContentItem) -> str:
    """获取条目的分类桶，避免跨领域误合并。"""
    if item.processing and item.processing.classification:
        return item.processing.classification.profile
    if isinstance(item.profile, str) and item.profile.strip():
        return item.profile.strip()
    return "default"


def _item_richness(item: ContentItem) -> Tuple[int, float]:
    """优先保留正文更完整、互动分数更高的条目。"""
    content_len = len((item.content or "").strip())
    score = item.metadata.get("score")
    numeric_score = float(score) if isinstance(score, (int, float)) else 0.0
    return (content_len, numeric_score)


def _is_similar_title(a: Set[str], b: Set[str], threshold: float = 0.65) -> bool:
    if len(a) < 4 or len(b) < 4:
        return False
    common = len(a & b)
    if common < 3:
        return False
    return (common / min(len(a), len(b))) >= threshold


def pre_dedup_by_title(
    items: Sequence[ContentItem],
    *,
    threshold: float = 0.65,
) -> Tuple[List[ContentItem], int]:
    """在同分类桶内按标题相似度本地去重，返回 (去重后列表, 移除条数)。"""
    if len(items) <= 1:
        return list(items), 0

    buckets: Dict[str, List[Tuple[int, ContentItem, Set[str]]]] = {}
    for idx, item in enumerate(items):
        bucket = _profile_bucket(item)
        buckets.setdefault(bucket, []).append((idx, item, _title_tokens(item.title)))

    kept_by_pos: Dict[int, ContentItem] = {}
    removed = 0

    for entries in buckets.values():
        groups: List[List[Tuple[int, ContentItem, Set[str]]]] = []
        for entry in entries:
            _, _, tokens = entry
            matched_group = None
            for group in groups:
                # 与组内代表条目的标题词集比对
                if _is_similar_title(tokens, group[0][2], threshold=threshold):
                    matched_group = group
                    break
            if matched_group is not None:
                matched_group.append(entry)
            else:
                groups.append([entry])

        for group in groups:
            if len(group) == 1:
                pos, item, _ = group[0]
                kept_by_pos[pos] = item
                continue
            # 选出正文最完整的条目，保留在组内最早出现的位置
            best_pos, best_item, _ = max(
                group,
                key=lambda e: (_item_richness(e[1]), -e[0]),
            )
            anchor_pos = min(e[0] for e in group)
            kept_by_pos[anchor_pos] = best_item
            removed += len(group) - 1

    result = [kept_by_pos[pos] for pos in sorted(kept_by_pos)]
    return result, removed
