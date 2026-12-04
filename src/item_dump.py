"""Inspect raw fetch output without running the AI stages."""

from __future__ import annotations

import json
from datetime import datetime
from html import escape as html_escape
from pathlib import Path
from typing import Iterable, Optional, Sequence

from rich.console import Console
from rich.markup import escape

from .models import ContentItem
from .orchestrator import FetchReport


def write_items_jsonl(items: Iterable[ContentItem], path: Path) -> int:
    """Write one JSON object per item, keeping every field the scrapers produced."""
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as handle:
        for item in items:
            handle.write(json.dumps(item.model_dump(mode="json"), ensure_ascii=False) + "\n")
            count += 1
    return count


def print_fetch_report(report: Optional[FetchReport], console: Console) -> None:
    """Print per-source status so empty or failed sources are not mistaken for silence."""
    if report is None:
        return

    console.print(f"\n[bold]Fetch report[/bold]  status={report.status}")
    for outcome in report.outcomes:
        line = (
            f"  {outcome.source_name:<12} {outcome.status:<16} "
            f"{len(outcome.items)} items"
        )
        if outcome.error:
            line += f"  error: {outcome.error}"
        console.print(escape(line))
        for source, error in outcome.failures.items():
            console.print(f"    - {escape(source)}: {escape(error)}", style="yellow")


def print_items(items: Sequence[ContentItem], console: Console) -> None:
    """Print every field a scraper filled, content included and untruncated."""
    for index, item in enumerate(items, start=1):
        content = item.content or ""
        console.print(
            f"\n[bold cyan]#{index}[/bold cyan] "
            f"[bold]{escape(item.source_type.value)}[/bold] {escape(item.title)}"
        )
        console.print(f"    id       {escape(item.id)}")
        console.print(f"    url      {escape(str(item.url))}")
        console.print(
            f"    author   {escape(item.author or '-')}    "
            f"published {item.published_at.isoformat()}"
        )
        console.print(
            "    meta     "
            + escape(json.dumps(item.metadata, ensure_ascii=False, default=str))
        )
        console.print(f"    content  {len(content)} chars")
        if content:
            console.print(content, markup=False, highlight=False, soft_wrap=True)
        else:
            console.print("    (empty)", style="dim")


_SOURCE_ORDER = (
    "github",
    "hackernews",
    "rss",
    "reddit",
    "twitter",
    "openbb",
    "telegram",
    "gdelt",
    "google_news",
)

_DOMAIN_ORDER = ("finance", "tech", "politics", "other")

_DOMAIN_LABELS = {
    "finance": "全球金融",
    "tech": "全球前沿科技",
    "politics": "全球政治",
    "other": "其他",
}

_PROFILE_TO_DOMAIN = {
    "finance-news": "finance",
    "tech-news": "tech",
    "tech-blog": "tech",
    "ai-creator": "tech",
    "politics-news": "politics",
}

_CATEGORY_TO_DOMAIN = {
    "finance": "finance",
    "economy": "finance",
    "equities": "finance",
    "tech": "tech",
    "ai-ml": "tech",
    "ai-news": "tech",
    "ai-tools": "tech",
    "ai-labs": "tech",
    "ai-agents": "tech",
    "oss": "tech",
    "politics": "politics",
    "geopolitics": "politics",
    "world": "politics",
}

_SOURCE_LABELS = {
    "github": "GitHub",
    "hackernews": "Hacker News",
    "rss": "RSS",
    "reddit": "Reddit",
    "twitter": "Twitter / X",
    "openbb": "OpenBB",
    "telegram": "Telegram",
    "gdelt": "GDELT",
    "google_news": "Google News",
}

_META_LABELS = {
    "score": "分数",
    "descendants": "总评论",
    "comment_count": "已取评论",
    "feed_name": "Feed",
    "subreddit": "板块",
    "channel": "频道",
    "domain": "域名",
    "sourcecountry": "国家",
    "language": "语言",
    "gn_query": "查询",
    "source_name": "媒体",
    "watchlist": "观察列表",
    "provider": "数据源",
    "symbols": "代码",
    "repo": "仓库",
    "tag": "版本",
    "prerelease": "预发布",
    "event_type": "事件",
    "category": "分类",
    "tags": "标签",
    "flair": "Flair",
    "upvote_ratio": "赞踩比",
    "num_comments": "评论数",
    "is_self": "自帖",
    "query": "查询",
    "msg_url": "消息链接",
    "tweet_id": "推文",
    "screen_name": "账号",
    "conversation_id": "会话",
    "favorite_count": "点赞",
    "retweet_count": "转发",
    "reply_count": "回复",
    "view_count": "浏览",
    "is_reply": "回复",
}

_META_SKIP: set[str] = {"tags"}

_CSS = """
:root{--bg:#f5f5f2;--panel:#fff;--border:#e2e1db;--text:#1f2328;--muted:#6d6a63;--accent:#1d5b8c}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.65 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
a{color:var(--accent)}
.layout{display:grid;grid-template-columns:208px minmax(0,1fr);gap:32px;max-width:1180px;margin:0 auto;padding:26px 24px 72px}
aside{position:sticky;top:24px;align-self:start;max-height:calc(100vh - 48px);overflow:auto}
.side-title{font-size:11px;letter-spacing:.12em;color:var(--muted);margin:0 0 8px 10px}
nav{display:flex;flex-direction:column;gap:2px}
nav a{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:6px 10px;border-radius:8px;color:var(--text);text-decoration:none;font-size:13px}
nav a:hover{background:#eceae4}
nav a b{font-weight:400;color:var(--muted);font-variant-numeric:tabular-nums}
nav .nav-domain{margin-top:8px;font-weight:600;color:#16324a}
nav .nav-domain:first-child{margin-top:0}
nav .nav-sub{padding-left:20px;font-size:12.5px;color:#4a4e54}
.side-note{font-size:11.5px;color:var(--muted);margin:16px 10px 0;line-height:1.7}
.page-head{display:flex;flex-wrap:wrap;gap:16px;justify-content:space-between;align-items:flex-end}
h1{font-size:21px;font-weight:500;margin:0 0 4px}
.sub{margin:0;font-size:12.5px;color:var(--muted)}
.sub b{font-weight:500;color:var(--text)}
.search input{width:260px;max-width:100%;padding:7px 10px;border:1px solid var(--border);border-radius:8px;background:var(--panel);font:inherit;font-size:12.5px;color:inherit}
.search input:focus{outline:2px solid #cfe0ef;outline-offset:1px}
.hint{display:block;margin-top:5px;font-size:11px;color:var(--muted);text-align:right}
.note{margin:14px 0 0;padding-left:10px;border-left:2px solid #d8d5cd;font-size:12px;color:#6d6a63}
code{font-family:ui-monospace,Consolas,monospace;font-size:11.5px;background:#efeee9;padding:1px 4px;border-radius:4px}
.domain-section{margin-top:32px}
.domain-section[hidden]{display:none}
.domain-head{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:8px 12px;background:#eceae4;border-radius:10px;margin-bottom:14px}
.domain-head h2{margin:0;font-size:16px;font-weight:600;color:#16324a}
.domain-count{font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums}
.group{margin-top:18px}
.group[hidden],.item[hidden]{display:none}
.group-head{display:flex;align-items:center;justify-content:space-between;gap:12px;padding-bottom:7px;border-bottom:1px solid var(--border)}
.group-head h3{margin:0;font-size:14px;font-weight:500}
.badge{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:500}
.count{font-size:11.5px;color:var(--muted);white-space:nowrap}
.item{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:14px 16px;margin-top:10px}
.item-head{display:flex;align-items:baseline;gap:8px}
.idx{font:11px/1 ui-monospace,Consolas,monospace;color:#a6a29a;flex:none}
.title{font-size:14.5px;font-weight:500;line-height:1.45;color:#16324a;text-decoration:none;word-break:break-word}
.title:hover{text-decoration:underline}
.meta{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:7px 0 10px;font-size:11.5px;color:var(--muted)}
.meta .time{font-variant-numeric:tabular-nums}
.chip{display:inline-flex;gap:4px;align-items:baseline;padding:1px 8px;border:1px solid var(--border);border-radius:999px;background:#f6f5f1;font-size:11px;color:#57544e;text-decoration:none;max-width:100%}
.chip b{font-weight:500;color:#8a857c}
.chip.link{color:var(--accent)}
.content{position:relative}
.content pre{margin:0;font-family:inherit;font-size:13px;line-height:1.72;white-space:pre-wrap;word-break:break-word;color:#2b2f33}
.content.clamped{max-height:300px;overflow:hidden}
.content.clamped::after{content:"";position:absolute;left:0;right:0;bottom:0;height:64px;background:linear-gradient(to bottom,rgba(255,255,255,0),#fff)}
.toggle{margin-top:6px;padding:3px 10px;font-size:11.5px;color:var(--accent);background:none;border:1px solid var(--border);border-radius:6px;cursor:pointer;font-family:inherit}
.toggle:hover{background:#f3f2ec}
.empty{font-size:12px;color:#a19d95;font-style:italic}
.alert{background:#fdf8ee;border:1px solid #ecd9b6;border-radius:10px;padding:11px 14px;margin-top:18px;font-size:12px}
.alert-title{font-weight:500;margin-bottom:4px;color:#7a5a1e}
.alert ul{margin:0;padding-left:18px;color:#6b6558}
.alert li{margin:2px 0;word-break:break-word}
.st{font-size:10.5px;padding:0 5px;border-radius:4px;border:1px solid #e0cfae}
footer{margin-top:40px;font-size:11px;color:#a19d95}
.s-github{background:#eef1f4;color:#24292f}
.s-hackernews{background:#fdf0e3;color:#a1521a}
.s-rss{background:#eaf4ea;color:#2f6b3a}
.s-reddit{background:#fdeee6;color:#a8451c}
.s-twitter{background:#eaf0fb;color:#1f4c8f}
.s-openbb{background:#f1edfb;color:#57348c}
.s-telegram{background:#e7f3fa;color:#1f6187}
.s-gdelt{background:#fbeef4;color:#8c2b56}
.s-google_news{background:#ecf3fb;color:#22518c}
@media (max-width:820px){.layout{grid-template-columns:1fr;padding:18px 14px 56px}aside{position:static;max-height:none;overflow:visible}nav{flex-direction:row;flex-wrap:wrap;gap:6px}nav a{border:1px solid var(--border);background:var(--panel)}.side-title,.side-note{display:none}.search input{width:100%}.hint{text-align:left}}
"""

_JS = """
const q=document.getElementById('q');
const items=[...document.querySelectorAll('.item')];
const groups=[...document.querySelectorAll('.group')];
const domains=[...document.querySelectorAll('.domain-section')];
q.addEventListener('input',()=>{
  const v=q.value.trim().toLowerCase();
  let shown=0;
  for(const el of items){
    const hit=!v||el.dataset.text.includes(v);
    el.hidden=!hit;
    if(hit) shown++;
  }
  for(const g of groups){
    const n=g.querySelectorAll('.item:not([hidden])').length;
    g.hidden=n===0;
    g.querySelector('.count').textContent=n+' 条';
  }
  for(const d of domains){
    const n=d.querySelectorAll('.item:not([hidden])').length;
    d.hidden=n===0;
    d.querySelector('.domain-count').textContent=n+' 条';
  }
  document.getElementById('shown').textContent=shown;
});
document.querySelectorAll('.toggle').forEach(btn=>{
  const box=btn.previousElementSibling;
  if(box.scrollHeight<=box.clientHeight+2){
    btn.remove();
    return;
  }
  btn.addEventListener('click',()=>{
    const clamped=box.classList.toggle('clamped');
    btn.textContent=clamped?'展开全文':'收起';
  });
});
"""


def _format_meta_value(value: object) -> str:
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, (list, tuple)):
        return "、".join(str(part) for part in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _render_chips(metadata: dict, source: str = "") -> str:
    chips = []
    for key, value in metadata.items():
        if key in _META_SKIP or value is None or value == "" or value == [] or value == {}:
            continue
        if key == "discussion_url":
            chips.append(
                f'<a class="chip link" href="{html_escape(str(value))}" '
                'target="_blank" rel="noreferrer">讨论页</a>'
            )
            continue
        text = _format_meta_value(value)
        if len(text) > 120:
            text = text[:117] + "..."
        if key == "score":
            label = {"hackernews": "HN 分", "reddit": "Reddit 赞"}.get(source, "平台分")
        else:
            label = _META_LABELS.get(key)
        if label:
            chips.append(f'<span class="chip"><b>{html_escape(label)}</b>{html_escape(text)}</span>')
        else:
            chips.append(f'<span class="chip">{html_escape(key)}: {html_escape(text)}</span>')
    return "".join(chips)


def _render_item(index: int, item: ContentItem) -> str:
    content = item.content or ""
    published = item.published_at.astimezone()
    search_text = " ".join(
        [
            item.title,
            content[:600],
            json.dumps(item.metadata, ensure_ascii=False, default=str),
        ]
    ).lower()

    if content:
        display = content.strip("\n")
        clamped = ' clamped' if len(display) > 900 else ""
        shown = f'<div class="content{clamped}"><pre>{html_escape(display)}</pre></div>'
        toggle = (
            '<button class="toggle" type="button">展开全文</button>'
            if len(content) > 900
            else ""
        )
        body = shown + toggle
    else:
        body = '<div class="empty">该源只提供标题，没有正文</div>'

    return (
        '<article class="item" '
        f'data-text="{html_escape(search_text)}">'
        '<div class="item-head">'
        f'<span class="idx">#{index}</span>'
        f'<a class="title" href="{html_escape(str(item.url))}" target="_blank" '
        f'rel="noreferrer">{html_escape(item.title)}</a>'
        "</div>"
        '<div class="meta">'
        f'<span class="time" title="{published.isoformat()}">'
        f"{published.strftime('%Y-%m-%d %H:%M')}</span>"
        f'<span>作者 {html_escape(item.author or "—")}</span>'
        f"{_render_chips(item.metadata, item.source_type.value)}"
        "</div>"
        f"{body}"
        "</article>"
    )


def _item_domain(item: ContentItem) -> str:
    profile_id: Optional[str] = None
    if item.processing and item.processing.classification:
        profile_id = item.processing.classification.profile
    elif isinstance(item.profile, str):
        profile_id = item.profile
    elif isinstance(item.profile, list) and item.profile:
        profile_id = item.profile[0]

    if profile_id and profile_id in _PROFILE_TO_DOMAIN:
        return _PROFILE_TO_DOMAIN[profile_id]

    raw_cat = str(item.metadata.get("category") or "").strip().lower()
    if raw_cat in _CATEGORY_TO_DOMAIN:
        return _CATEGORY_TO_DOMAIN[raw_cat]
    return "other"


def _render_group(
    domain: str, source: str, entries: Sequence[tuple[int, ContentItem]]
) -> str:
    label = _SOURCE_LABELS.get(source, source)
    rows = "".join(_render_item(index, item) for index, item in entries)
    return (
        f'<section class="group" id="src-{html_escape(domain)}-{html_escape(source)}">'
        '<div class="group-head">'
        f'<h3><span class="badge s-{html_escape(source)}">{html_escape(label)}</span></h3>'
        f'<span class="count">{len(entries)} 条</span>'
        "</div>"
        f"{rows}"
        "</section>"
    )


def _render_diagnostics(report: Optional[FetchReport]) -> str:
    if report is None:
        return ""

    rows = []
    for outcome in report.outcomes:
        if outcome.status not in {"failure", "partial_failure", "empty"}:
            continue
        detail = outcome.error or "; ".join(
            f"{name}: {error}" for name, error in outcome.failures.items()
        )
        rows.append(
            f"<li><b>{html_escape(outcome.source_name)}</b> "
            f'<span class="st">{html_escape(outcome.status)}</span> '
            f"{html_escape(detail or '0 条')}</li>"
        )
    if not rows:
        return ""
    return (
        '<div class="alert"><div class="alert-title">本次未取到数据的源</div>'
        f'<ul>{"".join(rows)}</ul></div>'
    )


def write_items_html(
    items: Iterable[ContentItem],
    report: Optional[FetchReport],
    path: Path,
    *,
    window_hours: Optional[int] = None,
    jsonl_name: Optional[str] = None,
) -> Path:
    """Write a self-contained HTML page grouping items by domain, then by source."""
    all_items = list(items)
    path.parent.mkdir(parents=True, exist_ok=True)

    # 先按三大类别分组，再在每个大类下按来源分组
    grouped: dict[str, dict[str, list[tuple[int, ContentItem]]]] = {}
    for index, item in enumerate(all_items, start=1):
        domain = _item_domain(item)
        source = item.source_type.value
        grouped.setdefault(domain, {}).setdefault(source, []).append((index, item))

    domain_order = sorted(
        grouped,
        key=lambda d: (_DOMAIN_ORDER.index(d) if d in _DOMAIN_ORDER else len(_DOMAIN_ORDER), d),
    )

    with_content = sum(1 for item in all_items if (item.content or "").strip())
    domain_sections = []
    nav_parts = []
    total_source_groups = 0

    for domain in domain_order:
        source_map = grouped[domain]
        source_order = sorted(
            source_map,
            key=lambda source: (
                _SOURCE_ORDER.index(source) if source in _SOURCE_ORDER else len(_SOURCE_ORDER),
                source,
            ),
        )
        total_source_groups += len(source_order)
        domain_total = sum(len(source_map[s]) for s in source_order)
        domain_label = _DOMAIN_LABELS.get(domain, domain)

        nav_parts.append(
            f'<a class="nav-domain" href="#dom-{html_escape(domain)}">'
            f"<span>{html_escape(domain_label)}</span>"
            f"<b>{domain_total}</b></a>"
        )
        sub_sections = []
        for source in source_order:
            entries = source_map[source]
            nav_parts.append(
                f'<a class="nav-sub" href="#src-{html_escape(domain)}-{html_escape(source)}">'
                f"<span>{html_escape(_SOURCE_LABELS.get(source, source))}</span>"
                f"<b>{len(entries)}</b></a>"
            )
            sub_sections.append(_render_group(domain, source, entries))

        domain_sections.append(
            f'<section class="domain-section" id="dom-{html_escape(domain)}">'
            '<div class="domain-head">'
            f"<h2>{html_escape(domain_label)}</h2>"
            f'<span class="domain-count">{domain_total} 条</span>'
            "</div>"
            f'{"".join(sub_sections)}'
            "</section>"
        )

    sections = "".join(domain_sections)
    nav = "".join(nav_parts)

    window_text = f"时间窗口 {window_hours} 小时 · " if window_hours is not None else ""
    source_text = f"{len(domain_order)} 个大类 · {total_source_groups} 个来源分组 · " if all_items else ""
    jsonl_link = (
        f'<br><a href="{html_escape(jsonl_name)}">原始 JSONL</a>' if jsonl_name else ""
    )
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    empty_state = '<p class="empty">本次没有抓到任何内容。</p>'

    html = (
        '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>Horizon 抓取结果 · {generated}</title>\n"
        f"<style>{_CSS}</style>\n</head>\n<body>\n"
        '<div class="layout">\n<aside>\n<div class="side-title">分类与来源</div>\n'
        f"<nav>{nav}</nav>\n"
        f'<p class="side-note">{len(all_items)} 条 · 窗口 {window_hours if window_hours is not None else "—"} 小时'
        f"{jsonl_link}</p>\n</aside>\n<main>\n"
        '<header class="page-head"><div>'
        "<h1>Horizon 抓取结果</h1>"
        f'<p class="sub">{source_text}共 <b>{len(all_items)}</b> 条 · '
        f"其中 <b>{with_content}</b> 条有正文 · {window_text}生成于 {generated}</p>"
        "</div>"
        '<div class="search"><input id="q" type="search" '
        'placeholder="过滤标题、正文、元数据">'
        f'<span class="hint">显示 <b id="shown">{len(all_items)}</b> 条</span></div>'
        "</header>\n"
        '<p class="note">卡片里的「HN 分 / Reddit 赞」是平台原始互动数据，不是 AI 评分。'
        "AI 的 0–10 分只在完整流水线里产生，<code>--dump-items</code> 不跑 AI。</p>\n"
        f"{_render_diagnostics(report)}\n"
        f"{sections or empty_state}\n"
        '<footer>由 <code>horizon --dump-items</code> 生成 · 时间按本机时区显示</footer>\n'
        "</main>\n</div>\n"
        f"<script>{_JS}</script>\n</body>\n</html>\n"
    )

    path.write_text(html, encoding="utf-8")
    return path
