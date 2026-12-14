"""Prompt constants and loader for topic deduplication."""

from pathlib import Path

TOPIC_DEDUP_SYSTEM = """You are a news deduplication assistant. Identify groups of news items that cover the same real-world event, hearing, release, or announcement.

Rules:
- Group items whenever they report on the same underlying event, even if different outlets focus on different angles, highlights/takeaways, quotes, or immediate reactions (for example, multiple articles covering the same congressional hearing, product launch, central bank rate decision, or breaking incident MUST be grouped together).
- Items about the same company or product but clearly separate independent events are NOT duplicates ("Gemma 4 released" vs "Gemma 4 jailbroken").
- When two items clearly describe the same event from different headlines or outlets, prefer merging them into one group and keeping the highest-scored / most comprehensive item as the primary."""


def load_topic_dedup_system(profiles_dir: str | Path = "profiles") -> str:
    """加载外置的去重策略 Prompt（profiles/dedup.md），缺失或为空时回退内置规则。"""
    custom_path = Path(profiles_dir) / "dedup.md"
    if custom_path.is_file():
        content = custom_path.read_text(encoding="utf-8").strip()
        if content:
            return content
    return TOPIC_DEDUP_SYSTEM

TOPIC_DEDUP_USER = """The following news items have already been sorted by importance score (descending). Identify which items are duplicates of each other.

{items}

Return a JSON object listing only the groups that contain duplicates (2+ items). Each group is a list of indices; the first index in each group is the primary item to keep.

Respond with valid JSON only:
{{
  "duplicates": [[<primary_idx>, <dup_idx>, ...], ...]
}}

If there are no duplicates at all, return: {{"duplicates": []}}"""
