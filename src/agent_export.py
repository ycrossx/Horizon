"""本地 Agent（如 Gemini / Codex）离线生成日报的指令包导出器。

当用户以 `--mode agent` 运行时，Horizon 仅执行零 API 费用的前置阶段：
抓取 -> URL 去重 -> HTML/噪声清洗 -> 本地三域预分类 -> 本地标题预去重，
并将分类后的独立网页与一份完整的 Prompt 指令包导出到 output/，
供用户直接交给本地 Agent 生成符合 Horizon 标准格式的最终日报 Markdown。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Sequence

from ._file_utils import _atomic_write_text
from .ai.prompting.deduplication import load_topic_dedup_system
from .models import Config, ContentItem
from .processing import ProfileRegistry
from .processing.content import select_content, split_content


def _resolve_item_profile(item: ContentItem, default_profile: str) -> str:
    if item.processing and item.processing.classification:
        return item.processing.classification.profile
    if isinstance(item.profile, str) and item.profile.strip() and item.profile.strip() != "auto":
        return item.profile.strip()
    return default_profile


def _format_quota_rules(config: Config) -> List[str]:
    lines: List[str] = []
    digest = config.digest
    if digest.max_items is not None:
        lines.append(f"- 全篇最终精选总条数上限：**{digest.max_items} 条**")
    if digest.category_groups:
        for group_key, group in digest.category_groups.items():
            cats = ", ".join(group.categories)
            limit_str = f"最多 {group.limit} 条" if group.limit is not None else "不限"
            lines.append(f"- 分组 `{group_key}`（包含 `{cats}`）：{limit_str}")
    for profile_id, settings in config.processing.profile_settings.items():
        if settings.threshold is not None:
            lines.append(f"- Profile `{profile_id}` 最低入选分：**{settings.threshold}/10**")
    return lines or ["- 未配置硬性上限，建议全篇控制在 20–25 条高价值资讯。"]


def build_agent_prompt_pack(
    items: Sequence[ContentItem],
    config: Config,
    profiles: ProfileRegistry,
    *,
    date_str: str | None = None,
    language: str = "zh",
    max_content_chars: int = 1200,
    html_report_name: str = "",
) -> str:
    """构建可直接交给本地 Agent（Gemini / Codex）的完整指令与原始数据文档。"""
    today = date_str or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    target_summary_path = f"data/summaries/horizon-{today}-{language}.md"

    grouped: Dict[str, List[ContentItem]] = defaultdict(list)
    for item in items:
        pid = _resolve_item_profile(item, profiles.default_profile)
        grouped[pid].append(item)

    ordered_profiles: List[str] = []
    for pid in config.digest.profile_order:
        if pid in grouped and pid not in ordered_profiles:
            ordered_profiles.append(pid)
    for pid in sorted(grouped.keys()):
        if pid not in ordered_profiles:
            ordered_profiles.append(pid)

    dedup_rules = load_topic_dedup_system(config.processing.profiles_dir)
    quota_lines = _format_quota_rules(config)

    parts: List[str] = [
        f"# Horizon 本地 Agent 日报生成任务（{today} · {language.upper()}）",
        "",
        "请作为专业资讯编辑，基于下方已清洗、已分类、已预去重的原始信息，完成**评分筛选、事件去重、中文深度汇总**，并输出标准 Horizon 日报 Markdown。",
        "",
        "## 一、交付要求",
        f"- **输出文件路径**：请将最终生成的 Markdown 保存为 `{target_summary_path}`（UTF-8）。",
        f"- **总抓取基数**：本次共收集并预去重后候选条目 **{len(items)} 条**"
        + (f"（对应独立预览网页：`output/{html_report_name}`）" if html_report_name else "")
        + "。",
        "- **输出语言**：简体中文；国家、地区、人名、机构等专有名词使用标准中文译名（例如 `Haiti -> 海地`），不确定时保留英文原名。",
        "- **禁止内部标记**：正文不得出现任何 `tool-1-1` 等内部编号或 HTML 标签。",
        "- **归档命令**：生成保存后，在项目根目录运行 `python -m src.archive_html` 即可自动渲染并入 `data/archive/` 局域网历史网页归档。",
        "",
        "## 二、筛选配额与阈值",
        *quota_lines,
        "",
        "## 三、同事件去重规则（来自 profiles/dedup.md）",
        "```markdown",
        dedup_rules,
        "```",
        "",
        "## 四、标准输出 Markdown 格式",
        "严格遵循以下结构（确保可被 `src/archive_html.py` 正确解析与检索）：",
        "```markdown",
        f"# Horizon 每日资讯 · {today}",
        "",
        f"> 从 {len(items)} 条内容中筛选出 N 条重要资讯。",
        "",
        "---",
        "",
        "**财经新闻**",
        "1. [标题](#item-finance-news-1) ⭐️ 9.0/10",
        "",
        "---",
        "",
        "## 财经新闻",
        "",
        '<a id="item-finance-news-1"></a>',
        "### [标题](原始URL) ⭐️ 9.0/10",
        "",
        "2-3 句核心事实摘要。",
        "",
        "来源 · 站点名 · 时间",
        "",
        "**「背景」** 关键背景补充。",
        "",
        "**「影响」** 对行业/市场/局势的实质影响。",
        "",
        "**标签**: `#tag1`, `#tag2`, `#tag3`",
        "```",
        "",
        "## 五、各板块评分与写作规则（来自 profiles/）",
    ]

    for pid in ordered_profiles:
        try:
            loaded = profiles.get(pid)
            display_name = loaded.localized_name(language)
            parts.extend(
                [
                    f"### {display_name}（`{pid}`）",
                    "",
                    "#### 评分标准（analysis.md）",
                    loaded.analysis_prompt.strip(),
                    "",
                    "#### 摘要规范（enrichment.md）",
                    loaded.enrichment_prompt.strip(),
                    "",
                ]
            )
        except Exception:
            parts.append(f"### `{pid}`\n")

    parts.append("## 六、已分类原始候选条目")
    parts.append("")

    for pid in ordered_profiles:
        try:
            display_name = profiles.get(pid).localized_name(language)
        except Exception:
            display_name = pid
        bucket = grouped[pid]
        parts.append(f"### {display_name}（`{pid}`，共 {len(bucket)} 条）")
        parts.append("")
        for idx, item in enumerate(bucket, start=1):
            source_name = (
                item.metadata.get("source_name")
                or item.metadata.get("subreddit")
                or item.metadata.get("channel")
                or item.source_type.value
            )
            content_parts = split_content(item.content)
            snippet = select_content(
                content_parts.main,
                max_content_chars,
                "head-middle-tail",
            ).strip()
            parts.append(f"#### [{pid} #{idx}] {item.title}")
            parts.append(
                f"- 来源：`{item.source_type.value}` / `{source_name}` | "
                f"时间：`{item.published_at.strftime('%Y-%m-%d %H:%M UTC')}`"
            )
            parts.append(f"- 链接：{item.url}")
            if snippet:
                parts.append(f"- 正文摘录：\n\n{snippet}")
            else:
                parts.append("- 正文摘录：（无正文，仅参考标题与来源）")
            parts.append("")

    return "\n".join(parts).rstrip() + "\n"


def write_agent_prompt_pack(
    items: Sequence[ContentItem],
    config: Config,
    profiles: ProfileRegistry,
    output_path: Path,
    *,
    date_str: str | None = None,
    language: str = "zh",
    max_content_chars: int = 1200,
    html_report_name: str = "",
) -> Path:
    """将本地 Agent 指令包原子写入指定路径。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    content = build_agent_prompt_pack(
        items,
        config,
        profiles,
        date_str=date_str,
        language=language,
        max_content_chars=max_content_chars,
        html_report_name=html_report_name,
    )
    _atomic_write_text(output_path, content)
    return output_path
