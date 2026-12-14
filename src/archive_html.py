"""静态日报 HTML 归档生成器。

将 data/summaries/ 下的历史 Markdown 日报渲染为：
1. 每日独立 HTML 页面（horizon-YYYY-MM-DD-<lang>.html），永久保存、支持页内搜索与板块跳转；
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
from typing import Dict, List, Optional, Tuple

import markdown

from ._file_utils import _atomic_write_text
from .storage.manager import safe_output_path

_FILENAME_RE = re.compile(r"^horizon-(\d{4}-\d{2}-\d{2})-([a-zA-Z0-9_-]+)\.md$")
_SECTION_RE = re.compile(r"^##\s+(.+?)\s*$")
_ANCHOR_RE = re.compile(r'^<a\s+id="([^"]+)"></a>\s*$')
_ITEM_HEADING_RE = re.compile(r"^###\s+\[(.+?)\]\((.+?)\)\s*(.*)$")
_SCORE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*/\s*10")
_TAGS_RE = re.compile(r"^\*\*(?:标签|Tags)\*\*:\s*(.+)$")
_STATS_RE = re.compile(r"^>\s*(.+)$")


@dataclass
class ArchiveEntry:
    """单期日报中的一条资讯摘要（用于跨期搜索索引）。"""

    anchor: str
    section: str
    title: str
    url: str
    score: str = ""
    snippet: str = ""
    tags: List[str] = field(default_factory=list)


@dataclass
class ArchiveIssue:
    """一期日报的元数据与解析结果。"""

    date: str
    lang: str
    md_path: Path
    html_filename: str
    stats_line: str
    sections: List[Tuple[str, int]]
    entries: List[ArchiveEntry]
    body_html: str


def _safe_json_for_script(obj: object) -> str:
    """将对象序列化为可安全嵌入 <script> 标签的 JSON 字符串。"""
    raw = json.dumps(obj, ensure_ascii=False)
    return raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _parse_summary_markdown(md_text: str) -> Tuple[str, List[Tuple[str, int]], List[ArchiveEntry]]:
    """从日报 Markdown 中提取统计行、板块计数与每条资讯的结构化信息。"""
    lines = md_text.splitlines()
    stats_line = ""
    current_section = ""
    section_counts: Dict[str, int] = {}
    section_order: List[str] = []
    entries: List[ArchiveEntry] = []

    pending_anchor = ""
    current_entry: Optional[ArchiveEntry] = None

    for raw_line in lines:
        line = raw_line.strip()
        if not stats_line and line.startswith(">"):
            m_stats = _STATS_RE.match(line)
            if m_stats:
                stats_line = m_stats.group(1).strip()
            continue

        m_sec = _SECTION_RE.match(line)
        if m_sec:
            current_section = m_sec.group(1).strip()
            if current_section not in section_counts:
                section_counts[current_section] = 0
                section_order.append(current_section)
            current_entry = None
            pending_anchor = ""
            continue

        m_anchor = _ANCHOR_RE.match(line)
        if m_anchor:
            pending_anchor = m_anchor.group(1).strip()
            continue

        m_item = _ITEM_HEADING_RE.match(line)
        if m_item and current_section:
            title = m_item.group(1).strip()
            url = m_item.group(2).strip()
            tail = m_item.group(3).strip()
            m_score = _SCORE_RE.search(tail)
            score = m_score.group(1) if m_score else ""
            entry = ArchiveEntry(
                anchor=pending_anchor,
                section=current_section,
                title=title,
                url=url,
                score=score,
            )
            entries.append(entry)
            section_counts[current_section] = section_counts.get(current_section, 0) + 1
            current_entry = entry
            pending_anchor = ""
            continue

        if current_entry is not None:
            if not line or line == "---":
                continue
            m_tags = _TAGS_RE.match(line)
            if m_tags:
                raw_tags = m_tags.group(1)
                current_entry.tags = [
                    t.strip().strip("`")
                    for t in raw_tags.split(",")
                    if t.strip()
                ]
                continue
            if not current_entry.snippet and not line.startswith("<") and not line.startswith("**「"):
                current_entry.snippet = line[:220]

    sections = [(sec, section_counts[sec]) for sec in section_order if section_counts.get(sec, 0) > 0]
    return stats_line, sections, entries


def _render_markdown_body(md_text: str) -> str:
    """将日报 Markdown 渲染为 HTML 正文（跳过顶部 H1，由页面 Header 展示）。"""
    stripped = md_text.lstrip()
    if stripped.startswith("# "):
        parts = stripped.split("\n", 1)
        md_text = parts[1].lstrip() if len(parts) > 1 else ""
    return markdown.markdown(
        md_text,
        extensions=["tables", "fenced_code", "sane_lists"],
    )


_SHARED_CSS = """
:root {
  --bg: #f6f7f9;
  --surface: #ffffff;
  --surface-alt: #f0f2f6;
  --text: #1c2026;
  --text-muted: #5a6472;
  --border: #e2e6ee;
  --accent: #2563eb;
  --accent-soft: #eff6ff;
  --shadow: 0 1px 3px rgba(15, 23, 42, 0.06);
}
[data-theme="dark"] {
  --bg: #0f131a;
  --surface: #171c26;
  --surface-alt: #1f2633;
  --text: #e6ebf2;
  --text-muted: #98a3b3;
  --border: #2a3342;
  --accent: #60a5fa;
  --accent-soft: #1e2a3d;
  --shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.7;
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
  max-width: 980px;
  margin: 0 auto;
  padding: 12px 18px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
  justify-content: space-between;
}
.brand {
  font-weight: 700;
  font-size: 1.05rem;
  color: var(--text);
  display: flex;
  align-items: center;
  gap: 8px;
}
.nav-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 5px 11px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface-alt);
  color: var(--text);
  font-size: 0.86rem;
  cursor: pointer;
}
.btn:hover { border-color: var(--accent); text-decoration: none; }
.container {
  max-width: 980px;
  margin: 22px auto 64px;
  padding: 0 18px;
}
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 20px 24px;
  box-shadow: var(--shadow);
  margin-bottom: 18px;
}
.search-box {
  width: 100%;
  padding: 10px 14px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  font-size: 0.95rem;
}
.search-box:focus {
  outline: none;
  border-color: var(--accent);
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}
.chip {
  font-size: 0.82rem;
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  border: 1px solid transparent;
  cursor: pointer;
}
.chip.active, .chip:hover {
  border-color: var(--accent);
  text-decoration: none;
}
.muted { color: var(--text-muted); font-size: 0.88rem; }
.article h2 {
  margin-top: 32px;
  padding-bottom: 8px;
  border-bottom: 2px solid var(--border);
  font-size: 1.32rem;
}
.article h3 {
  margin-top: 22px;
  margin-bottom: 8px;
  font-size: 1.08rem;
  line-height: 1.45;
}
.article blockquote {
  margin: 0 0 16px;
  padding: 10px 14px;
  border-left: 4px solid var(--accent);
  background: var(--surface-alt);
  border-radius: 0 8px 8px 0;
}
.article hr {
  border: 0;
  border-top: 1px solid var(--border);
  margin: 20px 0;
}
.article code {
  background: var(--surface-alt);
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 0.85em;
}
.article details {
  margin: 10px 0;
  padding: 8px 12px;
  background: var(--surface-alt);
  border-radius: 8px;
  font-size: 0.9rem;
}
.article details summary { cursor: pointer; font-weight: 600; }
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
.issue-title { font-size: 1.12rem; font-weight: 700; color: var(--text); }
.preview-list {
  margin: 10px 0 0;
  padding-left: 18px;
  font-size: 0.92rem;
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
  .card { padding: 14px 16px; }
  .topbar-inner { padding: 10px 14px; }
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


def _render_issue_page(
    issue: ArchiveIssue,
    *,
    prev_issue: Optional[ArchiveIssue],
    next_issue: Optional[ArchiveIssue],
) -> str:
    """渲染单期日报 HTML 页面。"""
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
    nav_links.append('<button class="btn" type="button" onclick="toggleTheme()">切换主题</button>')

    section_chips = "".join(
        f'<span class="chip" data-sec="{html.escape(sec)}">{html.escape(sec)} ({cnt})</span>'
        for sec, cnt in issue.sections
    )
    stats_html = f'<div class="muted">{html.escape(issue.stats_line)}</div>' if issue.stats_line else ""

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
      <h1 style="margin:0 0 6px;font-size:1.45rem;">{html.escape(title_text)}</h1>
      {stats_html}
      <div style="margin-top:12px;">
        <input id="pageSearch" class="search-box" type="search" placeholder="在当期日报中筛选关键词（标题、正文、标签）...">
      </div>
      <div class="chips" id="sectionChips">{section_chips}</div>
    </section>
    <article class="card article" id="articleBody">
      {issue.body_html}
    </article>
  </main>
  <script>{_THEME_SCRIPT}</script>
  <script>
  (function() {{
    const body = document.getElementById('articleBody');
    const searchInput = document.getElementById('pageSearch');
    // 为每个 h2 板块赋予锚点，方便顶部芯片一键跳转
    const h2s = Array.from(body.querySelectorAll('h2'));
    h2s.forEach((h2, idx) => {{
      h2.id = 'sec-' + idx;
    }});
    document.querySelectorAll('#sectionChips .chip').forEach((chip) => {{
      chip.addEventListener('click', () => {{
        const target = h2s.find(h => h.textContent.trim() === chip.dataset.sec);
        if (target) target.scrollIntoView({{ behavior: 'smooth', block: 'start' }});
      }});
    }});

    // 将正文按条目（a[id^="item-"] 或 h3）切分用于页内关键词高亮过滤
    const items = [];
    const nodes = Array.from(body.children);
    let current = null;
    for (const node of nodes) {{
      const isItemStart =
        (node.tagName === 'P' && node.querySelector('a[id^="item-"]')) ||
        (node.tagName === 'A' && (node.id || '').startsWith('item-')) ||
        node.tagName === 'H3';
      if (isItemStart && !(current && current.nodes.length === 1 && current.nodes[0].tagName !== 'H3' && node.tagName === 'H3')) {{
        current = {{ nodes: [node] }};
        items.push(current);
      }} else if (node.tagName === 'H2') {{
        current = null;
      }} else if (current) {{
        current.nodes.push(node);
      }}
    }}

    searchInput.addEventListener('input', () => {{
      const q = searchInput.value.trim().toLowerCase();
      for (const item of items) {{
        const text = item.nodes.map(n => n.textContent || '').join(' ').toLowerCase();
        const visible = !q || text.includes(q);
        for (const n of item.nodes) n.classList.toggle('hidden', !visible);
      }}
    }});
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
        preview_items = "".join(
            f'<li><a href="{html.escape(issue.html_filename)}#{html.escape(e.anchor)}">{html.escape(e.title)}</a>'
            + (f' <span class="muted">({html.escape(e.score)}/10)</span>' if e.score else "")
            + "</li>"
            for e in issue.entries[:5]
        )
        issue_cards.append(
            f"""<div class="issue-card">
  <div class="issue-header">
    <a class="issue-title" href="{html.escape(issue.html_filename)}">{html.escape(issue.date)} 日报 ({html.escape(issue.lang.upper())})</a>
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
            stats_line, sections, entries = _parse_summary_markdown(md_text)
            body_html = _render_markdown_body(md_text)
            issues.append(
                ArchiveIssue(
                    date=date_str,
                    lang=lang,
                    md_path=md_file,
                    html_filename=f"horizon-{date_str}-{lang}.html",
                    stats_line=stats_line,
                    sections=sections,
                    entries=entries,
                    body_html=body_html,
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Build static HTML archive from Horizon daily summaries.")
    parser.add_argument("--summaries-dir", default="data/summaries", help="Directory containing horizon-YYYY-MM-DD-*.md")
    parser.add_argument("--archive-dir", default="data/archive", help="Output directory for HTML archive")
    args = parser.parse_args()
    index_path, pages = build_html_archive(args.summaries_dir, args.archive_dir)
    print(f"Built HTML archive: {index_path} ({len(pages)} issue page(s))")


if __name__ == "__main__":
    main()
