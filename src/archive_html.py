"""静态日报 HTML 归档生成器。

将 data/summaries/ 下的历史 Markdown 日报渲染为：
1. 每日独立 HTML 页面（horizon-YYYY-MM-DD-<lang>.html）：
   - 重点前置：顶部展示「今日核心」高分重点卡片；
   - 高密度列表：按板块紧凑呈现，次要条目默认折叠；
   - 渐进式下钻：点击任意条目在右侧滑出详情抽屉，展示完整摘要、背景、影响、参考链接与标签，支持键盘上下切换与 Esc 关闭；
   - 支持页内实时检索、板块筛选与深浅主题切换。
2. 历史总览索引页（index.html），按日期倒序展示所有期次，并支持跨期标题/标签/摘要全文检索。

零外部 CDN 依赖，适合在局域网服务器上通过 Nginx 或静态文件服务长期访问。
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import html
import json
from pathlib import Path
import re
from typing import Dict, List, Optional, Sequence, Set, Tuple

import markdown

from ._file_utils import _atomic_write_text
from .models import ContentItem
from .storage.manager import safe_output_path

_FILENAME_RE = re.compile(r"^horizon-(\d{4}-\d{2}-\d{2})-([a-zA-Z0-9_-]+)\.md$")
_SECTION_RE = re.compile(r"^##\s+(.+?)\s*$")
_ANCHOR_RE = re.compile(r'^<a\s+id="([^"]+)"></a>\s*$')
_ITEM_HEADING_RE = re.compile(r"^###\s+\[(.+?)\]\((.+?)\)\s*(.*)$")
_ITEM_HEADING_PLAIN_RE = re.compile(r"^###\s+(.+?)\s*$")
_SCORE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*/\s*10")
_TAGS_RE = re.compile(r"^\*\*(?:标签|Tags)\*\*:\s*(.+)$")
_STATS_RE = re.compile(r"^>\s*(.+)$")
_BLOCK_RE = re.compile(r"^\*\*「(.+?)」\*\*\s*(.+)$")
_REF_LINK_RE = re.compile(r'<li>\s*<a\s+href="([^"]+)">(.*?)</a>\s*</li>', re.IGNORECASE)
_REF_PLAIN_RE = re.compile(r"<li>(.*?)</li>", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")


@dataclass
class ArchiveEntry:
    """单期日报中的一条资讯摘要与结构化详情。"""

    anchor: str
    section: str
    title: str
    url: str
    score: str = ""
    score_num: float = 0.0
    snippet: str = ""
    summary: str = ""
    meta_line: str = ""
    discussion_url: str = ""
    detail_blocks: List[Tuple[str, str]] = field(default_factory=list)
    references: List[Tuple[str, str]] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    extra_lines: List[str] = field(default_factory=list)


@dataclass
class ArchiveIssue:
    """一期日报的元数据与解析结果。"""

    date: str
    lang: str
    md_path: Path
    html_filename: str
    stats_line: str
    overview_lines: List[str]
    sections: List[Tuple[str, int]]
    entries: List[ArchiveEntry]
    body_html: str
    raw_html_filename: Optional[str] = None


def _safe_json_for_script(obj: object) -> str:
    """将对象序列化为可安全嵌入 <script> 标签的 JSON 字符串。"""
    raw = json.dumps(obj, ensure_ascii=False)
    return raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _unescape_md_text(text: str) -> str:
    """还原 summarizer 写入的常见 Markdown 反斜杠转义，便于纯文本展示。"""
    return re.sub(r"\\([\\`*_{}\[\]()<>#!|])", r"\1", html.unescape(text))


def _looks_like_meta_line(line: str) -> bool:
    """判断一行是否为来源元信息行（如 `rss · CNBC · 12月4日 06:03`）。"""
    if " · " not in line:
        return False
    first = line.split(" · ", 1)[0].strip().lower()
    return first in {
        "rss",
        "hackernews",
        "github",
        "reddit",
        "twitter",
        "telegram",
        "google_news",
        "gdelt",
        "openbb",
    } or len(line) <= 120


def _parse_summary_markdown(
    md_text: str,
) -> Tuple[str, List[str], List[Tuple[str, int]], List[ArchiveEntry]]:
    """从日报 Markdown 中提取统计行、今日总览、板块计数与每条资讯的结构化信息。"""
    lines = md_text.splitlines()
    stats_line = ""
    overview_lines: List[str] = []
    current_section = ""
    section_counts: Dict[str, int] = {}
    section_order: List[str] = []
    entries: List[ArchiveEntry] = []

    pending_anchor = ""
    current_entry: Optional[ArchiveEntry] = None
    in_details = False
    in_overview = False

    for raw_line in lines:
        line = raw_line.strip()

        if not stats_line and line.startswith(">"):
            m_stats = _STATS_RE.match(line)
            if m_stats:
                stats_line = _unescape_md_text(m_stats.group(1).strip())
            continue

        # 识别可选的顶部「今日核心/总览」区块（在第一个正文板块之前）
        if not current_section and line in {"## 今日总览", "## 今日一句话总览", "## Daily Overview"}:
            in_overview = True
            continue
        if in_overview:
            if line == "---" or line.startswith("## ") or line.startswith("**"):
                in_overview = False
            elif line.startswith("- ") or line.startswith("* "):
                overview_lines.append(_unescape_md_text(line[2:].strip()))
                continue
            elif line:
                overview_lines.append(_unescape_md_text(line))
                continue

        m_sec = _SECTION_RE.match(line)
        if m_sec:
            sec_title = _unescape_md_text(m_sec.group(1).strip())
            # 跳过纯导读/重点索引类 H2（若正文下方已有完整板块则仅解析含 ### 条目的板块）
            current_section = sec_title
            if current_section not in section_counts:
                section_counts[current_section] = 0
                section_order.append(current_section)
            current_entry = None
            pending_anchor = ""
            in_details = False
            continue

        m_anchor = _ANCHOR_RE.match(line)
        if m_anchor:
            pending_anchor = m_anchor.group(1).strip()
            continue

        m_item = _ITEM_HEADING_RE.match(line)
        if m_item and current_section:
            title = _unescape_md_text(m_item.group(1).strip())
            url = m_item.group(2).strip()
            tail = m_item.group(3).strip()
            m_score = _SCORE_RE.search(tail)
            score = m_score.group(1) if m_score else ""
            score_num = float(score) if score else 0.0
            anchor = pending_anchor or f"item-auto-{len(entries) + 1}"
            entry = ArchiveEntry(
                anchor=anchor,
                section=current_section,
                title=title,
                url=url,
                score=score,
                score_num=score_num,
            )
            entries.append(entry)
            section_counts[current_section] = section_counts.get(current_section, 0) + 1
            current_entry = entry
            pending_anchor = ""
            in_details = False
            continue

        if current_section and line.startswith("### "):
            m_plain = _ITEM_HEADING_PLAIN_RE.match(line)
            if m_plain:
                raw_title = m_plain.group(1).strip()
                m_score = _SCORE_RE.search(raw_title)
                score = m_score.group(1) if m_score else ""
                score_num = float(score) if score else 0.0
                clean_title = re.sub(r"\s*⭐️?\s*\d+(?:\.\d+)?\s*/\s*10\s*$", "", raw_title).strip()
                anchor = pending_anchor or f"item-auto-{len(entries) + 1}"
                entry = ArchiveEntry(
                    anchor=anchor,
                    section=current_section,
                    title=_unescape_md_text(clean_title),
                    url="",
                    score=score,
                    score_num=score_num,
                )
                entries.append(entry)
                section_counts[current_section] = section_counts.get(current_section, 0) + 1
                current_entry = entry
                pending_anchor = ""
                in_details = False
                continue

        if current_entry is not None:
            if not line or line == "---":
                continue

            if line.startswith("<details"):
                in_details = True
                continue
            if line.startswith("</details"):
                in_details = False
                continue
            if in_details:
                for ref_url, ref_title in _REF_LINK_RE.findall(line):
                    current_entry.references.append((html.unescape(ref_title).strip(), ref_url.strip()))
                if not _REF_LINK_RE.search(line):
                    for ref_text in _REF_PLAIN_RE.findall(line):
                        clean_ref = html.unescape(re.sub(r"<[^>]+>", "", ref_text)).strip()
                        if clean_ref:
                            current_entry.references.append((clean_ref, ""))
                continue

            m_tags = _TAGS_RE.match(line)
            if m_tags:
                raw_tags = m_tags.group(1)
                current_entry.tags = [
                    _unescape_md_text(t.strip().strip("`"))
                    for t in raw_tags.split(",")
                    if t.strip()
                ]
                continue

            m_block = _BLOCK_RE.match(line)
            if m_block:
                current_entry.detail_blocks.append(
                    (
                        _unescape_md_text(m_block.group(1).strip()),
                        _unescape_md_text(m_block.group(2).strip()),
                    )
                )
                continue

            if not current_entry.summary and not line.startswith("<"):
                clean_summary = _unescape_md_text(line)
                current_entry.summary = clean_summary
                current_entry.snippet = clean_summary[:180]
                continue

            if not current_entry.meta_line and _looks_like_meta_line(line):
                m_link = _MD_LINK_RE.search(line)
                if m_link:
                    current_entry.discussion_url = m_link.group(2).strip()
                    meta_clean = _MD_LINK_RE.sub("", line).rstrip(" ·")
                else:
                    meta_clean = line
                current_entry.meta_line = _unescape_md_text(meta_clean)
                continue

            if not line.startswith("<"):
                current_entry.extra_lines.append(_unescape_md_text(line))

    sections = [(sec, section_counts[sec]) for sec in section_order if section_counts.get(sec, 0) > 0]
    return stats_line, overview_lines, sections, entries


def _render_markdown_body(md_text: str) -> str:
    """将日报 Markdown 渲染为 HTML 正文（用于完整原文回退视图）。"""
    stripped = md_text.lstrip()
    if stripped.startswith("# "):
        parts = stripped.split("\n", 1)
        md_text = parts[1].lstrip() if len(parts) > 1 else ""
    return markdown.markdown(
        md_text,
        extensions=["tables", "fenced_code", "sane_lists"],
    )


def _score_tier(score_num: float) -> str:
    """根据评分返回视觉等级标识。"""
    if score_num >= 8.5:
        return "high"
    if score_num >= 7.5:
        return "mid"
    return "base"


def _select_highlights(entries: List[ArchiveEntry], max_count: int = 5) -> List[ArchiveEntry]:
    """挑选顶部「今日核心」重点条目（按分数降序，同分保留原序）。"""
    if not entries:
        return []
    target = min(max_count, len(entries))
    if len(entries) <= 4:
        target = min(2, len(entries))
    ranked = sorted(
        enumerate(entries),
        key=lambda pair: (-pair[1].score_num, pair[0]),
    )
    return [entry for _, entry in ranked[:target]]


_SHARED_CSS = """
:root {
  --bg: #f5f7fa;
  --surface: #ffffff;
  --surface-alt: #f0f3f8;
  --surface-hover: #f8fafd;
  --text: #161b22;
  --text-muted: #596371;
  --border: #e2e7ef;
  --accent: #2563eb;
  --accent-soft: #eff6ff;
  --score-high-bg: #fef2f2;
  --score-high-fg: #dc2626;
  --score-mid-bg: #eff6ff;
  --score-mid-fg: #1d4ed8;
  --score-base-bg: #f1f5f9;
  --score-base-fg: #475569;
  --shadow: 0 1px 3px rgba(15, 23, 42, 0.06);
  --shadow-lg: -8px 0 28px rgba(15, 23, 42, 0.14);
}
[data-theme="dark"] {
  --bg: #0d1117;
  --surface: #161b22;
  --surface-alt: #1f2633;
  --surface-hover: #1c222d;
  --text: #e6edf3;
  --text-muted: #8b949e;
  --border: #2b3340;
  --accent: #60a5fa;
  --accent-soft: #1b283c;
  --score-high-bg: #3b191d;
  --score-high-fg: #f87171;
  --score-mid-bg: #17253d;
  --score-mid-fg: #60a5fa;
  --score-base-bg: #212836;
  --score-base-fg: #94a3b8;
  --shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
  --shadow-lg: -8px 0 32px rgba(0, 0, 0, 0.55);
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.6;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  box-shadow: var(--shadow);
}
.topbar-inner {
  max-width: 1080px;
  margin: 0 auto;
  padding: 10px 18px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  justify-content: space-between;
}
.brand {
  font-weight: 700;
  font-size: 1.02rem;
  color: var(--text);
  display: flex;
  align-items: center;
  gap: 8px;
}
.nav-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 5px 10px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface-alt);
  color: var(--text);
  font-size: 0.84rem;
  cursor: pointer;
}
.btn:hover { border-color: var(--accent); text-decoration: none; }
.btn-primary {
  background: var(--accent);
  color: #ffffff;
  border-color: var(--accent);
}
.btn-primary:hover { opacity: 0.92; color: #ffffff; }
.container {
  max-width: 1080px;
  margin: 18px auto 64px;
  padding: 0 18px;
}
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 20px;
  box-shadow: var(--shadow);
  margin-bottom: 16px;
}
.header-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px 14px;
}
.search-row {
  display: flex;
  gap: 8px;
  margin-top: 10px;
  flex-wrap: wrap;
}
.search-box {
  flex: 1;
  min-width: 220px;
  padding: 8px 12px;
  border-radius: 9px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  font-size: 0.92rem;
}
.search-box:focus {
  outline: none;
  border-color: var(--accent);
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}
.chip {
  font-size: 0.8rem;
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--surface-alt);
  color: var(--text-muted);
  border: 1px solid var(--border);
  cursor: pointer;
  user-select: none;
}
.chip.active {
  background: var(--accent-soft);
  color: var(--accent);
  border-color: var(--accent);
  font-weight: 600;
}
.chip:hover { border-color: var(--accent); text-decoration: none; }
.muted { color: var(--text-muted); font-size: 0.86rem; }

/* 今日总览 */
.overview-box {
  margin-top: 10px;
  padding: 10px 14px;
  background: var(--surface-alt);
  border-left: 3px solid var(--accent);
  border-radius: 0 8px 8px 0;
  font-size: 0.9rem;
}
.overview-box ul {
  margin: 4px 0 0;
  padding-left: 18px;
}
.overview-box li { margin: 2px 0; }

/* L1 今日核心重点区 */
.section-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 0 0 10px;
  gap: 8px;
}
.section-heading h2 {
  margin: 0;
  font-size: 1.05rem;
  font-weight: 700;
  display: flex;
  align-items: center;
  gap: 6px;
}
.highlights-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 10px;
}
.hl-card {
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 14px;
  cursor: pointer;
  transition: border-color 0.15s ease, transform 0.12s ease;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.hl-card:hover {
  border-color: var(--accent);
  transform: translateY(-1px);
}
.hl-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 0.78rem;
}
.hl-title {
  font-weight: 650;
  font-size: 0.95rem;
  line-height: 1.4;
  color: var(--text);
}
.hl-snippet {
  font-size: 0.84rem;
  color: var(--text-muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

/* 评分与板块徽章 */
.score-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 36px;
  padding: 1px 6px;
  border-radius: 6px;
  font-size: 0.76rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}
.score-high { background: var(--score-high-bg); color: var(--score-high-fg); }
.score-mid { background: var(--score-mid-bg); color: var(--score-mid-fg); }
.score-base { background: var(--score-base-bg); color: var(--score-base-fg); }
.sec-tag {
  font-size: 0.74rem;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--surface);
  color: var(--text-muted);
  border: 1px solid var(--border);
}

/* L2 紧凑高密度列表 */
.sec-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px 16px;
  box-shadow: var(--shadow);
  margin-bottom: 14px;
}
.item-list {
  display: flex;
  flex-direction: column;
}
.item-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 9px 10px;
  border-radius: 8px;
  cursor: pointer;
  border-bottom: 1px solid var(--border);
  transition: background 0.12s ease;
}
.item-row:last-child { border-bottom: none; }
.item-row:hover { background: var(--surface-hover); }
.item-row.active-row {
  background: var(--accent-soft);
}
.item-main {
  flex: 1;
  min-width: 0;
}
.item-title-line {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}
.item-title {
  font-weight: 600;
  font-size: 0.94rem;
  color: var(--text);
  line-height: 1.38;
}
.item-source {
  font-size: 0.76rem;
  color: var(--text-muted);
  white-space: nowrap;
}
.item-snippet {
  margin-top: 2px;
  font-size: 0.84rem;
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.item-ext {
  flex-shrink: 0;
  font-size: 0.8rem;
  color: var(--text-muted);
  padding: 2px 6px;
  border-radius: 6px;
}
.item-ext:hover {
  background: var(--surface-alt);
  color: var(--accent);
  text-decoration: none;
}

/* L3 折叠次要条目 */
.more-toggle {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--border);
}
.more-btn {
  width: 100%;
  justify-content: center;
  background: transparent;
  color: var(--text-muted);
  font-size: 0.82rem;
}

/* 右侧详情抽屉 */
.drawer-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.36);
  z-index: 40;
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.18s ease;
}
.drawer-backdrop.open {
  opacity: 1;
  pointer-events: auto;
}
.drawer {
  position: fixed;
  top: 0;
  right: 0;
  width: min(560px, 94vw);
  height: 100vh;
  background: var(--surface);
  border-left: 1px solid var(--border);
  box-shadow: var(--shadow-lg);
  z-index: 50;
  transform: translateX(100%);
  transition: transform 0.2s cubic-bezier(0.22, 1, 0.36, 1);
  display: flex;
  flex-direction: column;
}
.drawer.open { transform: translateX(0); }
.drawer-header {
  padding: 14px 18px;
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.drawer-body {
  flex: 1;
  overflow-y: auto;
  padding: 18px 20px 28px;
}
.drawer-title {
  margin: 0 0 8px;
  font-size: 1.18rem;
  line-height: 1.42;
}
.drawer-meta {
  font-size: 0.83rem;
  color: var(--text-muted);
  margin-bottom: 14px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  align-items: center;
}
.drawer-summary {
  font-size: 0.96rem;
  line-height: 1.72;
  margin-bottom: 16px;
}
.detail-block {
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 11px 14px;
  margin-bottom: 10px;
  font-size: 0.9rem;
  line-height: 1.65;
}
.detail-block-label {
  font-weight: 700;
  color: var(--accent);
  margin-bottom: 4px;
  font-size: 0.84rem;
}
.drawer-refs {
  margin-top: 12px;
  font-size: 0.86rem;
}
.drawer-refs ul {
  margin: 6px 0 0;
  padding-left: 18px;
}
.drawer-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 14px;
}
.drawer-footer {
  padding: 10px 18px;
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  background: var(--surface);
}

/* 完整原文视图 & 归档索引页复用样式 */
.article h2 {
  margin-top: 28px;
  padding-bottom: 6px;
  border-bottom: 2px solid var(--border);
  font-size: 1.24rem;
}
.article h3 { margin-top: 20px; margin-bottom: 6px; font-size: 1.04rem; }
.article blockquote {
  margin: 0 0 14px;
  padding: 10px 14px;
  border-left: 4px solid var(--accent);
  background: var(--surface-alt);
  border-radius: 0 8px 8px 0;
}
.article hr { border: 0; border-top: 1px solid var(--border); margin: 18px 0; }
.article code {
  background: var(--surface-alt);
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 0.85em;
}
.issue-card {
  display: block;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 20px;
  margin-bottom: 14px;
  box-shadow: var(--shadow);
  transition: border-color 0.15s ease;
}
.issue-card:hover { border-color: var(--accent); }
.issue-header {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
}
.issue-title { font-size: 1.1rem; font-weight: 700; color: var(--text); }
.preview-list {
  margin: 10px 0 0;
  padding-left: 18px;
  font-size: 0.9rem;
  color: var(--text-muted);
}
.preview-list li { margin: 3px 0; }
.result-item {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 16px;
  margin-bottom: 10px;
}
.result-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 0.8rem;
  color: var(--text-muted);
  margin-bottom: 4px;
}
.hidden { display: none !important; }
@media (max-width: 640px) {
  .card, .sec-card { padding: 12px 14px; }
  .topbar-inner { padding: 10px 14px; }
  .highlights-grid { grid-template-columns: 1fr; }
  .item-snippet { white-space: normal; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
  .drawer { width: 100vw; }
}
"""

_THEME_SCRIPT = """
(function() {
  const saved = localStorage.getItem('horizon-theme');
  const preferDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  const theme = saved || (preferDark ? 'dark' : 'light');
  document.documentElement.setAttribute('data-theme', theme);
  window.toggleTheme = function() {
    const cur = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', cur);
    localStorage.setItem('horizon-theme', cur);
  };
})();
"""


def _render_compact_row(
    entry: ArchiveEntry,
    idx: int,
    *,
    extra_class: str = "",
    detail_level: str = "medium",
) -> str:
    """渲染单条行：按重要(full) / 次重要(medium) / 不重要(title_only)递进控制详略。"""
    tier = _score_tier(entry.score_num)
    score_text = html.escape(entry.score) if entry.score else "—"
    source_short = ""
    if entry.meta_line:
        parts = [p.strip() for p in entry.meta_line.split("·") if p.strip()]
        source_short = parts[1] if len(parts) >= 2 else parts[0]
    ext_link = (
        f'<a class="item-ext" href="{html.escape(entry.url)}" target="_blank" rel="noopener noreferrer" '
        f'title="打开原文" onclick="event.stopPropagation()">↗</a>'
        if entry.url
        else ""
    )
    snippet_html = ""
    if detail_level == "full" and entry.summary:
        snippet_html = (
            f'<div class="item-snippet" style="white-space:normal;display:-webkit-box;'
            f'-webkit-line-clamp:3;-webkit-box-orient:vertical;">{html.escape(entry.summary)}</div>'
        )
    elif detail_level == "medium" and entry.snippet:
        snippet_html = f'<div class="item-snippet">{html.escape(entry.snippet)}</div>'
    # detail_level == "title_only" 时不渲染摘要，只保留标题，信息密度最高

    tags_html = ""
    if detail_level == "full" and entry.tags:
        tags_html = (
            '<div class="chips" style="margin-top:4px;">'
            + "".join(f'<span class="sec-tag">{html.escape(t)}</span>' for t in entry.tags[:4])
            + "</div>"
        )
    source_html = (
        f'<span class="item-source">{html.escape(source_short)}</span>'
        if source_short and detail_level != "title_only"
        else ""
    )
    cls = f"item-row {extra_class}".strip()
    return (
        f'<div class="{cls}" data-idx="{idx}" data-anchor="{html.escape(entry.anchor)}" '
        f'data-sec="{html.escape(entry.section)}" role="button" tabindex="0">'
        f'<span class="score-badge score-{tier}">{score_text}</span>'
        f'<div class="item-main">'
        f'<div class="item-title-line">'
        f'<span class="item-title">{html.escape(entry.title)}</span>'
        f"{source_html}"
        f"</div>"
        f"{snippet_html}"
        f"{tags_html}"
        f"</div>"
        f"{ext_link}"
        f"</div>"
    )


def _render_issue_page(
    issue: ArchiveIssue,
    *,
    prev_issue: Optional[ArchiveIssue],
    next_issue: Optional[ArchiveIssue],
) -> str:
    """渲染单期日报 HTML 页面（重点前置 + 紧凑分层 + 右侧详情抽屉）。"""
    title_text = f"Horizon 日报 · {issue.date} ({issue.lang.upper()})"
    nav_links: List[str] = ['<a class="btn" href="index.html">← 全部归档</a>']
    if prev_issue is not None:
        nav_links.append(
            f'<a class="btn" href="{html.escape(prev_issue.html_filename)}">‹ 上一期 ({html.escape(prev_issue.date)})</a>'
        )
    if next_issue is not None:
        nav_links.append(
            f'<a class="btn" href="{html.escape(next_issue.html_filename)}">下一期 ({html.escape(next_issue.date)}) ›</a>'
        )
    if issue.raw_html_filename:
        nav_links.append(
            f'<a class="btn btn-primary" href="{html.escape(issue.raw_html_filename)}">当期全部原始资讯 ↗</a>'
        )
    nav_links.append('<button class="btn" id="viewModeBtn" type="button">完整长文视图</button>')
    nav_links.append('<button class="btn" type="button" onclick="toggleTheme()">切换主题</button>')

    section_chips = ['<span class="chip active" data-sec="__all__">全部 (' + str(len(issue.entries)) + ')</span>']
    section_chips.extend(
        f'<span class="chip" data-sec="{html.escape(sec)}">{html.escape(sec)} ({cnt})</span>'
        for sec, cnt in issue.sections
    )
    stats_html = f'<div class="muted">{html.escape(issue.stats_line)}</div>' if issue.stats_line else ""

    overview_html = ""
    if issue.overview_lines:
        ov_items = "".join(f"<li>{html.escape(line)}</li>" for line in issue.overview_lines)
        overview_html = f'<div class="overview-box"><strong>今日主线</strong><ul>{ov_items}</ul></div>'

    # 建立 entry -> global index 映射
    entry_index_map: Dict[int, int] = {id(e): i for i, e in enumerate(issue.entries)}

    # L1 今日核心卡片
    highlights = _select_highlights(issue.entries, max_count=5)
    hl_cards: List[str] = []
    for entry in highlights:
        idx = entry_index_map[id(entry)]
        tier = _score_tier(entry.score_num)
        score_text = html.escape(entry.score) if entry.score else "—"
        hl_cards.append(
            f'<div class="hl-card" data-idx="{idx}" data-anchor="{html.escape(entry.anchor)}" role="button" tabindex="0">'
            f'<div class="hl-top">'
            f'<span class="sec-tag">{html.escape(entry.section)}</span>'
            f'<span class="score-badge score-{tier}">⭐ {score_text}</span>'
            f"</div>"
            f'<div class="hl-title">{html.escape(entry.title)}</div>'
            f'<div class="hl-snippet">{html.escape(entry.snippet)}</div>'
            f"</div>"
        )
    highlights_section = (
        f"""<section class="card" id="highlightsSection">
      <div class="section-heading">
        <h2>今日核心重点</h2>
        <span class="muted">点击任意卡片查看详细背景与影响</span>
      </div>
      <div class="highlights-grid">{"".join(hl_cards)}</div>
    </section>"""
        if hl_cards
        else ""
    )

    # L2 板块精选 + L3 板块折叠区
    entries_by_section: Dict[str, List[ArchiveEntry]] = {}
    for entry in issue.entries:
        entries_by_section.setdefault(entry.section, []).append(entry)

    section_cards: List[str] = []
    primary_limit_per_section = 6
    for sec_name, _ in issue.sections:
        sec_entries = entries_by_section.get(sec_name, [])
        if not sec_entries:
            continue
        primary_entries: List[ArchiveEntry] = []
        secondary_entries: List[ArchiveEntry] = []
        for pos, entry in enumerate(sec_entries):
            if pos < primary_limit_per_section or entry.score_num >= 8.0:
                primary_entries.append(entry)
            else:
                secondary_entries.append(entry)

        primary_rows = "".join(
            _render_compact_row(
                e,
                entry_index_map[id(e)],
                detail_level="full" if e.score_num >= 8.5 else ("medium" if e.score_num >= 7.5 else "title_only"),
            )
            for e in primary_entries
        )
        secondary_html = ""
        if secondary_entries:
            sec_rows = "".join(
                _render_compact_row(
                    e,
                    entry_index_map[id(e)],
                    extra_class="secondary-row",
                    detail_level="title_only",
                )
                for e in secondary_entries
            )
            secondary_html = (
                f'<div class="secondary-list hidden">{sec_rows}</div>'
                f'<div class="more-toggle">'
                f'<button class="btn more-btn" type="button" data-count="{len(secondary_entries)}">'
                f"展开其余 {len(secondary_entries)} 条次要资讯 ▾"
                f"</button></div>"
            )

        section_cards.append(
            f"""<section class="sec-card" data-sec-block="{html.escape(sec_name)}">
      <div class="section-heading">
        <h2>{html.escape(sec_name)} <span class="muted" style="font-weight:400;">({len(sec_entries)})</span></h2>
      </div>
      <div class="item-list">{primary_rows}</div>
      {secondary_html}
    </section>"""
        )

    # 序列化所有条目详情供抽屉使用
    entries_payload = [
        {
            "idx": i,
            "anchor": e.anchor,
            "section": e.section,
            "title": e.title,
            "url": e.url,
            "score": e.score,
            "scoreTier": _score_tier(e.score_num),
            "summary": e.summary,
            "meta": e.meta_line,
            "discussionUrl": e.discussion_url,
            "blocks": [{"label": lbl, "content": cnt} for lbl, cnt in e.detail_blocks],
            "references": [{"title": rt, "url": ru} for rt, ru in e.references],
            "tags": e.tags,
            "extra": e.extra_lines,
        }
        for i, e in enumerate(issue.entries)
    ]
    entries_json = _safe_json_for_script(entries_payload)

    return f"""<!DOCTYPE html>
<html lang="{html.escape(issue.lang)}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title_text)}</title>
  <style>{_SHARED_CSS}</style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand">Horizon · {html.escape(issue.date)}</div>
      <nav class="nav-actions">{"".join(nav_links)}</nav>
    </div>
  </header>
  <main class="container">
    <section class="card">
      <div class="header-row">
        <h1 style="margin:0;font-size:1.35rem;">{html.escape(title_text)}</h1>
        {stats_html}
      </div>
      {overview_html}
      <div class="search-row">
        <input id="pageSearch" class="search-box" type="search" placeholder="筛选关键词（标题、摘要、背景、标签）... 按 ↑/↓ 切换详情，Esc 关闭">
      </div>
      <div class="chips" id="sectionChips">{"".join(section_chips)}</div>
    </section>

    <div id="compactView">
      {highlights_section}
      <div id="sectionsContainer">{"".join(section_cards)}</div>
      <div id="emptyFilterTip" class="card muted hidden">当前筛选条件下暂无匹配资讯。</div>
    </div>

    <article class="card article hidden" id="articleBody">
      {issue.body_html}
    </article>
  </main>

  <div class="drawer-backdrop" id="drawerBackdrop"></div>
  <aside class="drawer" id="detailDrawer" aria-hidden="true">
    <div class="drawer-header">
      <div style="display:flex;align-items:center;gap:8px;">
        <span class="sec-tag" id="drawerSec"></span>
        <span class="score-badge" id="drawerScore"></span>
      </div>
      <div style="display:flex;align-items:center;gap:6px;">
        <a class="btn btn-primary" id="drawerOriginLink" href="#" target="_blank" rel="noopener noreferrer">打开原文 ↗</a>
        <button class="btn" id="drawerCloseBtn" type="button" title="关闭 (Esc)">✕</button>
      </div>
    </div>
    <div class="drawer-body" id="drawerBody"></div>
    <div class="drawer-footer">
      <button class="btn" id="drawerPrevBtn" type="button">← 上一条</button>
      <span class="muted" id="drawerPos"></span>
      <button class="btn" id="drawerNextBtn" type="button">下一条 →</button>
    </div>
  </aside>

  <script>{_THEME_SCRIPT}</script>
  <script>
  (function() {{
    const entries = {entries_json};
    const searchInput = document.getElementById('pageSearch');
    const chips = Array.from(document.querySelectorAll('#sectionChips .chip'));
    const secBlocks = Array.from(document.querySelectorAll('[data-sec-block]'));
    const hlSection = document.getElementById('highlightsSection');
    const emptyTip = document.getElementById('emptyFilterTip');
    const compactView = document.getElementById('compactView');
    const articleBody = document.getElementById('articleBody');
    const viewModeBtn = document.getElementById('viewModeBtn');

    const drawer = document.getElementById('detailDrawer');
    const backdrop = document.getElementById('drawerBackdrop');
    const drawerSec = document.getElementById('drawerSec');
    const drawerScore = document.getElementById('drawerScore');
    const drawerOriginLink = document.getElementById('drawerOriginLink');
    const drawerBody = document.getElementById('drawerBody');
    const drawerPos = document.getElementById('drawerPos');
    const drawerPrevBtn = document.getElementById('drawerPrevBtn');
    const drawerNextBtn = document.getElementById('drawerNextBtn');
    const drawerCloseBtn = document.getElementById('drawerCloseBtn');

    let activeSection = '__all__';
    let currentIdx = -1;
    let isFullMode = false;

    function esc(s) {{
      return String(s || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
    }}

    function entryMatches(e, q) {{
      if (!q) return true;
      const hay = (
        e.section + ' ' + e.title + ' ' + e.summary + ' ' + e.meta + ' ' +
        (e.tags || []).join(' ') + ' ' +
        (e.blocks || []).map(b => b.label + ' ' + b.content).join(' ')
      ).toLowerCase();
      return q.split(/\\s+/).filter(Boolean).every(t => hay.includes(t));
    }}

    function applyFilters() {{
      const q = searchInput.value.trim().toLowerCase();
      let totalVisible = 0;

      if (hlSection) {{
        hlSection.classList.toggle('hidden', Boolean(q) || activeSection !== '__all__');
      }}

      secBlocks.forEach(block => {{
        const sec = block.dataset.secBlock;
        const secMatch = activeSection === '__all__' || activeSection === sec;
        if (!secMatch) {{
          block.classList.add('hidden');
          return;
        }}
        const rows = Array.from(block.querySelectorAll('.item-row'));
        const secList = block.querySelector('.secondary-list');
        const moreToggle = block.querySelector('.more-toggle');
        let secVisible = 0;
        let secSecondaryVisible = 0;

        rows.forEach(row => {{
          const e = entries[Number(row.dataset.idx)];
          const ok = entryMatches(e, q);
          row.classList.toggle('hidden', !ok);
          if (ok) {{
            secVisible += 1;
            if (row.classList.contains('secondary-row')) secSecondaryVisible += 1;
          }}
        }});

        if (secList && moreToggle) {{
          if (q) {{
            secList.classList.toggle('hidden', secSecondaryVisible === 0);
            moreToggle.classList.add('hidden');
          }} else {{
            const expanded = moreToggle.dataset.expanded === '1';
            secList.classList.toggle('hidden', !expanded);
            moreToggle.classList.remove('hidden');
          }}
        }}

        block.classList.toggle('hidden', secVisible === 0);
        totalVisible += secVisible;
      }});

      emptyTip.classList.toggle('hidden', totalVisible > 0);
    }}

    // 板块芯片筛选
    chips.forEach(chip => {{
      chip.addEventListener('click', () => {{
        activeSection = chip.dataset.sec || '__all__';
        chips.forEach(c => c.classList.toggle('active', c === chip));
        applyFilters();
      }});
    }});

    searchInput.addEventListener('input', applyFilters);

    // L3 折叠展开按钮
    document.querySelectorAll('.more-btn').forEach(btn => {{
      btn.addEventListener('click', () => {{
        const toggleWrap = btn.closest('.more-toggle');
        const secCard = btn.closest('.sec-card');
        const secList = secCard.querySelector('.secondary-list');
        const expanded = toggleWrap.dataset.expanded === '1';
        toggleWrap.dataset.expanded = expanded ? '0' : '1';
        secList.classList.toggle('hidden', expanded);
        const cnt = btn.dataset.count || '';
        btn.textContent = expanded ? ('展开其余 ' + cnt + ' 条次要资讯 ▾') : '收起次要资讯 ▴';
      }});
    }});

    // 紧凑视图 / 完整长文视图切换
    viewModeBtn.addEventListener('click', () => {{
      isFullMode = !isFullMode;
      compactView.classList.toggle('hidden', isFullMode);
      articleBody.classList.toggle('hidden', !isFullMode);
      viewModeBtn.textContent = isFullMode ? '返回紧凑视图' : '完整长文视图';
    }});

    function openDrawer(idx) {{
      if (idx < 0 || idx >= entries.length) return;
      currentIdx = idx;
      const e = entries[idx];

      drawerSec.textContent = e.section;
      drawerScore.textContent = e.score ? ('⭐ ' + e.score + '/10') : '—';
      drawerScore.className = 'score-badge score-' + (e.scoreTier || 'base');

      if (e.url) {{
        drawerOriginLink.href = e.url;
        drawerOriginLink.classList.remove('hidden');
      }} else {{
        drawerOriginLink.classList.add('hidden');
      }}

      let htmlParts = [];
      htmlParts.push('<h2 class="drawer-title">' + esc(e.title) + '</h2>');
      let metaHtml = '';
      if (e.meta) metaHtml += '<span>' + esc(e.meta) + '</span>';
      if (e.discussionUrl) {{
        metaHtml += '<a href="' + esc(e.discussionUrl) + '" target="_blank" rel="noopener noreferrer">社区讨论 ↗</a>';
      }}
      if (metaHtml) htmlParts.push('<div class="drawer-meta">' + metaHtml + '</div>');

      if (e.summary) {{
        htmlParts.push('<div class="drawer-summary">' + esc(e.summary) + '</div>');
      }}
      if (e.extra && e.extra.length) {{
        e.extra.forEach(line => {{
          htmlParts.push('<div class="drawer-summary">' + esc(line) + '</div>');
        }});
      }}
      if (e.blocks && e.blocks.length) {{
        e.blocks.forEach(b => {{
          htmlParts.push(
            '<div class="detail-block">' +
            '<div class="detail-block-label">' + esc(b.label) + '</div>' +
            '<div>' + esc(b.content) + '</div>' +
            '</div>'
          );
        }});
      }}
      if (e.references && e.references.length) {{
        const refLis = e.references.map(r => (
          r.url
            ? '<li><a href="' + esc(r.url) + '" target="_blank" rel="noopener noreferrer">' + esc(r.title || r.url) + '</a></li>'
            : '<li>' + esc(r.title) + '</li>'
        )).join('');
        htmlParts.push('<div class="drawer-refs"><strong>参考链接</strong><ul>' + refLis + '</ul></div>');
      }}
      if (e.tags && e.tags.length) {{
        const tagChips = e.tags.map(t => (
          '<span class="chip drawer-tag-chip" data-tag="' + esc(t) + '">' + esc(t) + '</span>'
        )).join('');
        htmlParts.push('<div class="drawer-tags">' + tagChips + '</div>');
      }}

      drawerBody.innerHTML = htmlParts.join('');
      drawerBody.scrollTop = 0;

      // 点击抽屉内标签快速过滤
      drawerBody.querySelectorAll('.drawer-tag-chip').forEach(tc => {{
        tc.addEventListener('click', () => {{
          searchInput.value = tc.dataset.tag || '';
          closeDrawer();
          applyFilters();
        }});
      }});

      drawerPos.textContent = (idx + 1) + ' / ' + entries.length;
      drawerPrevBtn.disabled = idx <= 0;
      drawerNextBtn.disabled = idx >= entries.length - 1;

      document.querySelectorAll('.item-row.active-row').forEach(el => el.classList.remove('active-row'));
      document.querySelectorAll('.item-row[data-idx="' + idx + '"]').forEach(el => el.classList.add('active-row'));

      drawer.classList.add('open');
      drawer.setAttribute('aria-hidden', 'false');
      backdrop.classList.add('open');
      if (e.anchor && history.replaceState) {{
        history.replaceState(null, '', '#' + e.anchor);
      }}
    }}

    function closeDrawer() {{
      drawer.classList.remove('open');
      drawer.setAttribute('aria-hidden', 'true');
      backdrop.classList.remove('open');
      currentIdx = -1;
    }}

    document.addEventListener('click', (ev) => {{
      const trigger = ev.target.closest('.item-row, .hl-card');
      if (trigger && trigger.dataset.idx !== undefined) {{
        openDrawer(Number(trigger.dataset.idx));
      }}
    }});

    document.addEventListener('keydown', (ev) => {{
      if (ev.target && (ev.target.tagName === 'INPUT' || ev.target.tagName === 'TEXTAREA')) {{
        if (ev.key === 'Escape') ev.target.blur();
        return;
      }}
      if (currentIdx === -1) return;
      if (ev.key === 'Escape') closeDrawer();
      else if (ev.key === 'ArrowDown' || ev.key === 'j') {{
        ev.preventDefault();
        if (currentIdx + 1 < entries.length) openDrawer(currentIdx + 1);
      }} else if (ev.key === 'ArrowUp' || ev.key === 'k') {{
        ev.preventDefault();
        if (currentIdx - 1 >= 0) openDrawer(currentIdx - 1);
      }}
    }});

    drawerCloseBtn.addEventListener('click', closeDrawer);
    backdrop.addEventListener('click', closeDrawer);
    drawerPrevBtn.addEventListener('click', () => {{ if (currentIdx > 0) openDrawer(currentIdx - 1); }});
    drawerNextBtn.addEventListener('click', () => {{ if (currentIdx + 1 < entries.length) openDrawer(currentIdx + 1); }});

    // 支持从归档索引页通过 #anchor 直接定位并打开详情抽屉
    if (location.hash) {{
      const anchor = location.hash.slice(1);
      const found = entries.find(e => e.anchor === anchor);
      if (found) openDrawer(found.idx);
    }}
  }})();
  </script>
</body>
</html>
"""


def _render_index_page(issues: List[ArchiveIssue]) -> str:
    """渲染历史归档总览与跨期全文检索页（index.html）。"""
    issue_cards: List[str] = []
    search_records: List[Dict[str, object]] = []

    for issue in issues:
        sec_chips = "".join(
            f'<span class="chip">{html.escape(sec)} · {cnt}</span>'
            for sec, cnt in issue.sections
        )
        top_entries = _select_highlights(issue.entries, max_count=5)
        preview_items = "".join(
            f'<li><a href="{html.escape(issue.html_filename)}#{html.escape(e.anchor)}">{html.escape(e.title)}</a>'
            + (f' <span class="muted">({html.escape(e.score)}/10)</span>' if e.score else "")
            + "</li>"
            for e in top_entries
        )
        raw_badge = (
            f' <a class="chip" href="{html.escape(issue.raw_html_filename)}" style="margin-left:6px;">全部原始资讯 ↗</a>'
            if issue.raw_html_filename
            else ""
        )
        issue_cards.append(
            f"""<div class="issue-card">
  <div class="issue-header">
    <div><a class="issue-title" href="{html.escape(issue.html_filename)}">{html.escape(issue.date)} 日报 ({html.escape(issue.lang.upper())})</a>{raw_badge}</div>
    <span class="muted">{html.escape(issue.stats_line or f"共 {len(issue.entries)} 条")}</span>
  </div>
  <div class="chips">{sec_chips}</div>
  <ul class="preview-list">{preview_items}</ul>
</div>"""
        )

        for entry in issue.entries:
            search_records.append(
                {
                    "date": issue.date,
                    "lang": issue.lang,
                    "href": f"{issue.html_filename}#{entry.anchor}" if entry.anchor else issue.html_filename,
                    "section": entry.section,
                    "title": entry.title,
                    "score": entry.score,
                    "snippet": entry.snippet,
                    "tags": entry.tags,
                }
            )

    empty_tip = '<div class="card muted">暂无历史日报。</div>' if not issue_cards else ""
    index_json = _safe_json_for_script(search_records)

    return f"""<!DOCTYPE html>
<html lang="zh">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Horizon 日报归档</title>
  <style>{_SHARED_CSS}</style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand">Horizon 日报归档</div>
      <nav class="nav-actions">
        <span class="muted">共 {len(issues)} 期 · {len(search_records)} 条资讯</span>
        <button class="btn" type="button" onclick="toggleTheme()">切换主题</button>
      </nav>
    </div>
  </header>
  <main class="container">
    <section class="card">
      <input id="globalSearch" class="search-box" type="search" placeholder="跨期全文检索：输入关键词（如 英伟达、加息、Qwen、美联储、地缘）...">
      <div class="muted" id="searchStatus" style="margin-top:8px;">支持按标题、摘要、板块、标签与日期（如 2026-12）实时检索历史日报</div>
    </section>
    <section id="searchResults" class="hidden"></section>
    <section id="issueList">
      {empty_tip}
      {"".join(issue_cards)}
    </section>
  </main>
  <script>{_THEME_SCRIPT}</script>
  <script>
  (function() {{
    const records = {index_json};
    const input = document.getElementById('globalSearch');
    const resultsEl = document.getElementById('searchResults');
    const listEl = document.getElementById('issueList');
    const statusEl = document.getElementById('searchStatus');

    function esc(s) {{
      return String(s || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
    }}

    input.addEventListener('input', () => {{
      const q = input.value.trim().toLowerCase();
      if (!q) {{
        resultsEl.classList.add('hidden');
        listEl.classList.remove('hidden');
        statusEl.textContent = '支持按标题、摘要、板块、标签与日期实时检索历史日报';
        return;
      }}
      const terms = q.split(/\\s+/).filter(Boolean);
      const matched = records.filter(r => {{
        const hay = (r.date + ' ' + r.section + ' ' + r.title + ' ' + r.snippet + ' ' + (r.tags || []).join(' ')).toLowerCase();
        return terms.every(t => hay.includes(t));
      }});
      statusEl.textContent = '找到 ' + matched.length + ' 条匹配结果';
      listEl.classList.add('hidden');
      resultsEl.classList.remove('hidden');
      if (!matched.length) {{
        resultsEl.innerHTML = '<div class="card muted">未找到匹配的历史资讯。</div>';
        return;
      }}
      resultsEl.innerHTML = matched.slice(0, 100).map(r => {{
        const score = r.score ? ' · ⭐ ' + esc(r.score) + '/10' : '';
        return '<div class="result-item">' +
          '<div class="result-meta"><span>' + esc(r.date) + '</span><span>· ' + esc(r.section) + score + '</span></div>' +
          '<div><a href="' + esc(r.href) + '" style="font-weight:600;">' + esc(r.title) + '</a></div>' +
          (r.snippet ? '<div class="muted" style="margin-top:4px;">' + esc(r.snippet) + '</div>' : '') +
        '</div>';
      }}).join('');
    }});
  }})();
  </script>
</body>
</html>
"""


def build_html_archive(
    summaries_dir: Path | str = Path("data/summaries"),
    archive_dir: Path | str = Path("data/archive"),
) -> Tuple[Path, List[Path]]:
    """扫描 summaries_dir 下的全部 Markdown 日报，构建静态 HTML 归档站点。

    Returns:
        (index.html 路径, 生成的单期 HTML 路径列表)
    """
    summaries_path = Path(summaries_dir)
    archive_path = Path(archive_dir)
    archive_path.mkdir(parents=True, exist_ok=True)

    issues: List[ArchiveIssue] = []
    if summaries_path.exists():
        for md_file in sorted(summaries_path.glob("horizon-*.md"), reverse=True):
            m = _FILENAME_RE.match(md_file.name)
            if not m:
                continue
            date_str, lang = m.group(1), m.group(2)
            md_text = md_file.read_text(encoding="utf-8")
            stats_line, overview_lines, sections, entries = _parse_summary_markdown(md_text)
            body_html = _render_markdown_body(md_text)
            raw_filename = f"raw-{date_str}.html"
            raw_exists = (archive_path / raw_filename).is_file()
            issues.append(
                ArchiveIssue(
                    date=date_str,
                    lang=lang,
                    md_path=md_file,
                    html_filename=f"horizon-{date_str}-{lang}.html",
                    stats_line=stats_line,
                    overview_lines=overview_lines,
                    sections=sections,
                    entries=entries,
                    body_html=body_html,
                    raw_html_filename=raw_filename if raw_exists else None,
                )
            )

    # 按日期倒序、语言正序排列
    issues.sort(key=lambda it: (it.date, it.lang), reverse=True)

    generated_pages: List[Path] = []
    for idx, issue in enumerate(issues):
        next_issue = issues[idx - 1] if idx > 0 else None
        prev_issue = issues[idx + 1] if idx + 1 < len(issues) else None
        page_html = _render_issue_page(issue, prev_issue=prev_issue, next_issue=next_issue)
        page_path = safe_output_path(archive_path, issue.html_filename)
        _atomic_write_text(page_path, page_html)
        generated_pages.append(page_path)

    index_html = _render_index_page(issues)
    index_path = safe_output_path(archive_path, "index.html")
    _atomic_write_text(index_path, index_html)

    return index_path, generated_pages


def build_raw_archive_page(
    date_str: str,
    all_items: Sequence[ContentItem],
    *,
    selected_ids: Set[str] | None = None,
    dedup_removed_ids: Set[str] | None = None,
    profile_names: Optional[Dict[str, Dict[str, str]]] = None,
    archive_dir: Path | str = Path("data/archive"),
    summary_html_filename: Optional[str] = None,
    important_threshold: float = 8.0,
    secondary_threshold: float = 6.0,
) -> Path:
    """生成当期全量原始资讯归档页（raw-YYYY-MM-DD.html）。

    保留所有候选与被去重条目，按「重要 → 次重要 → 不重要」三档详略递进展示：
    - 重要（入选深度总结或评分 >= important_threshold）：展示完整 AI 简评、标签与来源；
    - 次重要（评分 >= secondary_threshold）：展示单行精简摘要与来源；
    - 不重要（低于次重要阈值、未评分或被去重保留）：仅展示标题；
    点击任意条目均可在右侧抽屉中查看完整原始正文与详情。
    """
    archive_path = Path(archive_dir)
    archive_path.mkdir(parents=True, exist_ok=True)
    selected_set = selected_ids or set()
    dedup_set = dedup_removed_ids or set()
    names_map = profile_names or {}

    def _resolve_profile(it: ContentItem) -> str:
        if it.processing and it.processing.classification:
            return it.processing.classification.profile
        if isinstance(it.profile, str) and it.profile.strip() and it.profile.strip() != "auto":
            return it.profile.strip()
        return "unclassified"

    def _display_section(pid: str) -> str:
        localized = names_map.get(pid, {})
        return localized.get("zh") or localized.get("default") or pid

    def _item_score(it: ContentItem) -> Optional[float]:
        if it.processing and it.processing.analysis and it.processing.analysis.score is not None:
            return float(it.processing.analysis.score)
        return None

    # 分类归档并按分数降序排列
    records: List[Dict[str, object]] = []
    tier_buckets: Dict[str, List[int]] = {"important": [], "secondary": [], "minor": []}
    section_counts: Dict[str, int] = {}

    def _sort_key(pair: Tuple[int, ContentItem]) -> Tuple[int, int, float, int]:
        pos, it = pair
        is_dedup = it.id in dedup_set
        is_sel = it.id in selected_set
        sc = _item_score(it)
        score_val = sc if sc is not None else -1.0
        # 顺序：非去重优先 -> 入选深度总结优先 -> 分数高优先 -> 原序
        return (1 if is_dedup else 0, 0 if is_sel else 1, -score_val, pos)

    sorted_items = [it for _, it in sorted(enumerate(all_items), key=_sort_key)]

    for idx, it in enumerate(sorted_items):
        pid = _resolve_profile(it)
        sec_name = _display_section(pid)
        section_counts[sec_name] = section_counts.get(sec_name, 0) + 1

        sc = _item_score(it)
        is_selected = it.id in selected_set
        is_dedup = it.id in dedup_set
        analysis = it.processing.analysis if it.processing else None
        summary = (analysis.summary or "").strip() if analysis else ""
        reason = (analysis.reason or "").strip() if analysis else ""
        tags = list(analysis.tags) if analysis and analysis.tags else []

        if is_dedup:
            tier = "minor"
        elif is_selected or (sc is not None and sc >= important_threshold):
            tier = "important"
        elif sc is not None and sc >= secondary_threshold:
            tier = "secondary"
        else:
            tier = "minor"

        source_name = (
            it.metadata.get("feed_name")
            or it.metadata.get("subreddit")
            or it.metadata.get("channel")
            or it.author
            or it.source_type.value
        )
        time_str = (
            f"{it.published_at.month}月{it.published_at.day}日 {it.published_at:%H:%M}"
            if it.published_at
            else ""
        )
        meta_line = " · ".join(p for p in [it.source_type.value, str(source_name), time_str] if p)
        raw_content = (it.content or "").strip()

        rec = {
            "idx": idx,
            "tier": tier,
            "isSelected": is_selected,
            "isDedup": is_dedup,
            "section": sec_name,
            "title": it.title,
            "url": str(it.url),
            "score": f"{sc:.1f}" if sc is not None else "",
            "scoreTier": _score_tier(sc or 0.0),
            "summary": summary,
            "reason": reason,
            "meta": meta_line,
            "sourceShort": str(source_name),
            "tags": tags,
            "content": raw_content[:6000],
        }
        records.append(rec)
        tier_buckets[tier].append(idx)

    def _render_raw_row(rec: Dict[str, object], level: str) -> str:
        idx_val = rec["idx"]
        score_str = str(rec["score"]) if rec["score"] else ("去重" if rec["isDedup"] else "—")
        score_cls = "score-base" if rec["isDedup"] else f"score-{rec['scoreTier']}"
        badges = [f'<span class="sec-tag">{html.escape(str(rec["section"]))}</span>']
        if rec["isSelected"]:
            badges.append('<span class="sec-tag" style="color:var(--accent);border-color:var(--accent);">已入选深度总结</span>')
        if rec["isDedup"]:
            badges.append('<span class="sec-tag">去重保留</span>')

        snippet_html = ""
        if level == "important" and rec["summary"]:
            snippet_html = (
                '<div class="item-snippet" style="white-space:normal;display:-webkit-box;'
                f'-webkit-line-clamp:3;-webkit-box-orient:vertical;">{html.escape(str(rec["summary"]))}</div>'
            )
        elif level == "secondary" and rec["summary"]:
            snippet_html = f'<div class="item-snippet">{html.escape(str(rec["summary"])[:160])}</div>'

        tags_html = ""
        if level == "important" and rec["tags"]:
            tags_html = (
                '<div class="chips" style="margin-top:4px;">'
                + "".join(f'<span class="sec-tag">#{html.escape(str(t))}</span>' for t in rec["tags"][:5])  # type: ignore[index]
                + "</div>"
            )
        source_html = (
            f'<span class="item-source">{html.escape(str(rec["sourceShort"]))}</span>'
            if level != "minor" and rec["sourceShort"]
            else ""
        )
        ext_link = (
            f'<a class="item-ext" href="{html.escape(str(rec["url"]))}" target="_blank" rel="noopener noreferrer" '
            f'title="打开原文" onclick="event.stopPropagation()">↗</a>'
            if rec["url"]
            else ""
        )
        return (
            f'<div class="item-row raw-row" data-idx="{idx_val}" data-tier="{level}" '
            f'data-dedup="{"1" if rec["isDedup"] else "0"}" data-sec="{html.escape(str(rec["section"]))}" '
            f'role="button" tabindex="0">'
            f'<span class="score-badge {score_cls}">{html.escape(score_str)}</span>'
            f'<div class="item-main">'
            f'<div class="item-title-line">'
            f'<span class="item-title">{html.escape(str(rec["title"]))}</span>'
            f'{"".join(badges)}'
            f"{source_html}"
            f"</div>"
            f"{snippet_html}"
            f"{tags_html}"
            f"</div>"
            f"{ext_link}"
            f"</div>"
        )

    tier_meta = [
        ("important", "重要资讯（完整展示）", "已入选深度总结或高分重点"),
        ("secondary", "次重要资讯（精简展示）", "保留单行摘要，点击抽屉看原始正文"),
        ("minor", "不重要及去重保留（仅标题）", "极简标题速览，点击任意标题仍可查看原始正文"),
    ]
    tier_sections_html: List[str] = []
    for tier_key, heading, desc in tier_meta:
        idxs = tier_buckets[tier_key]
        if not idxs:
            continue
        rows_html = "".join(_render_raw_row(records[i], tier_key) for i in idxs)
        tier_sections_html.append(
            f"""<section class="sec-card" data-tier-block="{tier_key}">
      <div class="section-heading">
        <h2>{html.escape(heading)} <span class="muted" style="font-weight:400;">({len(idxs)})</span></h2>
        <span class="muted">{html.escape(desc)}</span>
      </div>
      <div class="item-list">{rows_html}</div>
    </section>"""
        )

    nav_links = ['<a class="btn" href="index.html">← 全部归档</a>']
    if summary_html_filename:
        nav_links.append(
            f'<a class="btn btn-primary" href="{html.escape(summary_html_filename)}">查看当期精选日报</a>'
        )
    nav_links.append('<button class="btn" type="button" onclick="toggleTheme()">切换主题</button>')

    sec_chips = ['<span class="chip active" data-sec="__all__">全部板块 (' + str(len(records)) + ')</span>']
    sec_chips.extend(
        f'<span class="chip" data-sec="{html.escape(sec)}">{html.escape(sec)} ({cnt})</span>'
        for sec, cnt in sorted(section_counts.items(), key=lambda x: -x[1])
    )
    tier_chips = "".join(
        [
            f'<span class="chip active" data-tier="__all__">全部级别 ({len(records)})</span>',
            f'<span class="chip" data-tier="important">重要 ({len(tier_buckets["important"])})</span>',
            f'<span class="chip" data-tier="secondary">次重要 ({len(tier_buckets["secondary"])})</span>',
            f'<span class="chip" data-tier="minor">不重要/去重 ({len(tier_buckets["minor"])})</span>',
        ]
    )

    records_json = _safe_json_for_script(records)
    title_text = f"Horizon 当期全量原始资讯 · {date_str}"
    stats_text = (
        f"共保留 {len(records)} 条原始资讯 · "
        f"重要 {len(tier_buckets['important'])} · "
        f"次重要 {len(tier_buckets['secondary'])} · "
        f"不重要/去重 {len(tier_buckets['minor'])}"
    )

    page_html = f"""<!DOCTYPE html>
<html lang="zh">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title_text)}</title>
  <style>{_SHARED_CSS}</style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand">Horizon 原始池 · {html.escape(date_str)}</div>
      <nav class="nav-actions">{"".join(nav_links)}</nav>
    </div>
  </header>
  <main class="container">
    <section class="card">
      <div class="header-row">
        <h1 style="margin:0;font-size:1.32rem;">{html.escape(title_text)}</h1>
        <div class="muted">{html.escape(stats_text)}</div>
      </div>
      <div class="search-row">
        <input id="rawSearch" class="search-box" type="search" placeholder="在全部原始资讯中搜索关键词（标题、AI简评、原始正文、标签）...">
      </div>
      <div class="chips" id="tierChips">{tier_chips}</div>
      <div class="chips" id="secChips">{"".join(sec_chips)}</div>
    </section>

    <div id="rawSections">{"".join(tier_sections_html)}</div>
    <div id="emptyRawTip" class="card muted hidden">当前筛选条件下暂无匹配资讯。</div>
  </main>

  <div class="drawer-backdrop" id="drawerBackdrop"></div>
  <aside class="drawer" id="detailDrawer" aria-hidden="true">
    <div class="drawer-header">
      <div style="display:flex;align-items:center;gap:8px;">
        <span class="sec-tag" id="drawerSec"></span>
        <span class="score-badge" id="drawerScore"></span>
      </div>
      <div style="display:flex;align-items:center;gap:6px;">
        <a class="btn btn-primary" id="drawerOriginLink" href="#" target="_blank" rel="noopener noreferrer">打开原文 ↗</a>
        <button class="btn" id="drawerCloseBtn" type="button" title="关闭 (Esc)">✕</button>
      </div>
    </div>
    <div class="drawer-body" id="drawerBody"></div>
    <div class="drawer-footer">
      <button class="btn" id="drawerPrevBtn" type="button">← 上一条</button>
      <span class="muted" id="drawerPos"></span>
      <button class="btn" id="drawerNextBtn" type="button">下一条 →</button>
    </div>
  </aside>

  <script>{_THEME_SCRIPT}</script>
  <script>
  (function() {{
    const records = {records_json};
    const searchInput = document.getElementById('rawSearch');
    const tierChips = Array.from(document.querySelectorAll('#tierChips .chip'));
    const secChips = Array.from(document.querySelectorAll('#secChips .chip'));
    const tierBlocks = Array.from(document.querySelectorAll('[data-tier-block]'));
    const emptyTip = document.getElementById('emptyRawTip');

    const drawer = document.getElementById('detailDrawer');
    const backdrop = document.getElementById('drawerBackdrop');
    const drawerSec = document.getElementById('drawerSec');
    const drawerScore = document.getElementById('drawerScore');
    const drawerOriginLink = document.getElementById('drawerOriginLink');
    const drawerBody = document.getElementById('drawerBody');
    const drawerPos = document.getElementById('drawerPos');
    const drawerPrevBtn = document.getElementById('drawerPrevBtn');
    const drawerNextBtn = document.getElementById('drawerNextBtn');
    const drawerCloseBtn = document.getElementById('drawerCloseBtn');

    let activeTier = '__all__';
    let activeSec = '__all__';
    let currentIdx = -1;

    function esc(s) {{
      return String(s || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
    }}

    function applyFilters() {{
      const q = searchInput.value.trim().toLowerCase();
      const terms = q ? q.split(/\\s+/).filter(Boolean) : [];
      let totalVisible = 0;

      tierBlocks.forEach(block => {{
        const blockTier = block.dataset.tierBlock;
        if (activeTier !== '__all__' && activeTier !== blockTier) {{
          block.classList.add('hidden');
          return;
        }}
        let blockVis = 0;
        block.querySelectorAll('.raw-row').forEach(row => {{
          const r = records[Number(row.dataset.idx)];
          const secOk = activeSec === '__all__' || r.section === activeSec;
          let qOk = true;
          if (terms.length) {{
            const hay = (r.section + ' ' + r.title + ' ' + r.summary + ' ' + r.reason + ' ' + r.content + ' ' + (r.tags || []).join(' ')).toLowerCase();
            qOk = terms.every(t => hay.includes(t));
          }}
          const vis = secOk && qOk;
          row.classList.toggle('hidden', !vis);
          if (vis) blockVis += 1;
        }});
        block.classList.toggle('hidden', blockVis === 0);
        totalVisible += blockVis;
      }});
      emptyTip.classList.toggle('hidden', totalVisible > 0);
    }}

    tierChips.forEach(chip => {{
      chip.addEventListener('click', () => {{
        activeTier = chip.dataset.tier || '__all__';
        tierChips.forEach(c => c.classList.toggle('active', c === chip));
        applyFilters();
      }});
    }});

    secChips.forEach(chip => {{
      chip.addEventListener('click', () => {{
        activeSec = chip.dataset.sec || '__all__';
        secChips.forEach(c => c.classList.toggle('active', c === chip));
        applyFilters();
      }});
    }});

    searchInput.addEventListener('input', applyFilters);

    function openDrawer(idx) {{
      if (idx < 0 || idx >= records.length) return;
      currentIdx = idx;
      const r = records[idx];

      drawerSec.textContent = r.section;
      drawerScore.textContent = r.score ? ('⭐ ' + r.score + '/10') : (r.isDedup ? '去重保留' : '未评分');
      drawerScore.className = 'score-badge ' + (r.isDedup ? 'score-base' : ('score-' + (r.scoreTier || 'base')));

      if (r.url) {{
        drawerOriginLink.href = r.url;
        drawerOriginLink.classList.remove('hidden');
      }} else {{
        drawerOriginLink.classList.add('hidden');
      }}

      const parts = ['<h2 class="drawer-title">' + esc(r.title) + '</h2>'];
      if (r.meta) parts.push('<div class="drawer-meta"><span>' + esc(r.meta) + '</span></div>');
      if (r.summary) {{
        parts.push('<div class="detail-block"><div class="detail-block-label">AI 简评</div><div>' + esc(r.summary) + '</div></div>');
      }}
      if (r.reason) {{
        parts.push('<div class="detail-block"><div class="detail-block-label">评分依据</div><div>' + esc(r.reason) + '</div></div>');
      }}
      if (r.content) {{
        parts.push('<div class="detail-block"><div class="detail-block-label">原始正文</div><div style="white-space:pre-wrap;word-break:break-word;">' + esc(r.content) + '</div></div>');
      }}
      if (r.tags && r.tags.length) {{
        parts.push('<div class="drawer-tags">' + r.tags.map(t => '<span class="chip">#' + esc(t) + '</span>').join('') + '</div>');
      }}

      drawerBody.innerHTML = parts.join('');
      drawerBody.scrollTop = 0;
      drawerPos.textContent = (idx + 1) + ' / ' + records.length;
      drawerPrevBtn.disabled = idx <= 0;
      drawerNextBtn.disabled = idx >= records.length - 1;

      document.querySelectorAll('.raw-row.active-row').forEach(el => el.classList.remove('active-row'));
      document.querySelectorAll('.raw-row[data-idx="' + idx + '"]').forEach(el => el.classList.add('active-row'));

      drawer.classList.add('open');
      drawer.setAttribute('aria-hidden', 'false');
      backdrop.classList.add('open');
    }}

    function closeDrawer() {{
      drawer.classList.remove('open');
      drawer.setAttribute('aria-hidden', 'true');
      backdrop.classList.remove('open');
      currentIdx = -1;
    }}

    document.addEventListener('click', ev => {{
      const row = ev.target.closest('.raw-row');
      if (row && row.dataset.idx !== undefined) openDrawer(Number(row.dataset.idx));
    }});
    document.addEventListener('keydown', ev => {{
      if (ev.target && ev.target.tagName === 'INPUT') return;
      if (currentIdx === -1) return;
      if (ev.key === 'Escape') closeDrawer();
      else if (ev.key === 'ArrowDown' || ev.key === 'j') {{ ev.preventDefault(); if (currentIdx + 1 < records.length) openDrawer(currentIdx + 1); }}
      else if (ev.key === 'ArrowUp' || ev.key === 'k') {{ ev.preventDefault(); if (currentIdx - 1 >= 0) openDrawer(currentIdx - 1); }}
    }});

    drawerCloseBtn.addEventListener('click', closeDrawer);
    backdrop.addEventListener('click', closeDrawer);
    drawerPrevBtn.addEventListener('click', () => {{ if (currentIdx > 0) openDrawer(currentIdx - 1); }});
    drawerNextBtn.addEventListener('click', () => {{ if (currentIdx + 1 < records.length) openDrawer(currentIdx + 1); }});
  }})();
  </script>
</body>
</html>
"""
    out_path = safe_output_path(archive_path, f"raw-{date_str}.html")
    _atomic_write_text(out_path, page_html)
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build static HTML archive from Horizon daily summaries.")
    parser.add_argument("--summaries-dir", default="data/summaries", help="Directory containing horizon-YYYY-MM-DD-*.md")
    parser.add_argument("--archive-dir", default="data/archive", help="Output directory for HTML archive")
    args = parser.parse_args()
    index_path, pages = build_html_archive(args.summaries_dir, args.archive_dir)
    print(f"Built HTML archive: {index_path} ({len(pages)} issue page(s))")


if __name__ == "__main__":
    main()
