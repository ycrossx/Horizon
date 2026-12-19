"""Starter Story Top N 独立追踪器（不调用 LLM）。

严格遵循公开 RSS 方案：
- 仅抓取 Starter Story 官方 YouTube 频道公开 RSS 与/或官方公开播客 RSS；
- 绝不绕过主站登录墙、付费墙或验证码；
- 若配置的是 YouTube 频道主页 URL（如 ``https://www.youtube.com/@starterstory``），
  则通过标准 HTML ``<link rel="alternate" type="application/rss+xml">`` 发现公开 RSS 地址。
"""

from __future__ import annotations

from calendar import timegm
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
from bs4 import BeautifulSoup
import feedparser
import httpx

from ..health import record_tracker_health
from .store import load_tracker_config, save_snapshot


_YOUTUBE_RSS_RE = re.compile(
    r"https://www\.youtube\.com/feeds/videos\.xml\?channel_id=[A-Za-z0-9_-]+"
)


def _clean_html_summary(raw: str, max_len: int = 320) -> str:
    if not raw:
        return ""
    text = BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 3].rstrip() + "..."
    return text


def _entry_published_iso(entry: Any) -> Optional[str]:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        try:
            dt = datetime.fromtimestamp(timegm(parsed), tz=timezone.utc)
            return dt.isoformat()
        except Exception:
            pass
    raw = entry.get("published") or entry.get("updated")
    return str(raw) if raw else None


def discover_youtube_rss_url(html: str) -> Optional[str]:
    """从 YouTube 频道页 HTML 的标准 link 标签或页面元数据中提取公开 RSS URL。"""
    soup = BeautifulSoup(html, "html.parser")
    for link in soup.find_all("link", rel="alternate"):
        href = str(link.get("href") or "").strip()
        if "feeds/videos.xml" in href:
            return href
    match = _YOUTUBE_RSS_RE.search(html or "")
    if match:
        return match.group(0)
    return None


def parse_rss_entries(
    xml_text: str,
    *,
    feed_name: str,
    feed_kind: str = "rss",
) -> List[Dict[str, Any]]:
    """解析公开 RSS/Atom XML 为统一的追踪条目列表。"""
    parsed = feedparser.parse(xml_text)
    items: List[Dict[str, Any]] = []

    for entry in parsed.entries or []:
        title = str(entry.get("title") or "").strip()
        link = str(entry.get("link") or "").strip()
        if not title or not link:
            continue

        entry_id = str(entry.get("id") or entry.get("yt_videoid") or link).strip()
        raw_desc = (
            entry.get("summary")
            or entry.get("description")
            or (entry.get("media_description") if hasattr(entry, "get") else "")
            or ""
        )
        description = _clean_html_summary(str(raw_desc))
        published_at = _entry_published_iso(entry)
        author = str(entry.get("author") or feed_name).strip()

        tags: List[str] = [feed_kind]
        for tag in entry.get("tags") or []:
            term = str(tag.get("term") or "").strip() if isinstance(tag, dict) else ""
            if term and term not in tags and len(tags) < 5:
                tags.append(term)

        items.append(
            {
                "id": entry_id,
                "title": title,
                "url": link,
                "description": description,
                "author": author,
                "published_at": published_at,
                "updated_at": published_at,
                "metrics": {
                    "kind": feed_kind,
                },
                "tags": tags,
                "source_label": feed_name,
            }
        )
    return items


async def _fetch_single_feed(
    feed: Dict[str, Any],
    client: httpx.AsyncClient,
) -> List[Dict[str, Any]]:
    url = str(feed.get("url") or "").strip()
    name = str(feed.get("name") or url).strip()
    kind = str(feed.get("kind") or "rss").strip().lower()
    headers = {
        "User-Agent": "Horizon-StarterStory-Tracker/1.0 (+public-rss)",
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, text/html",
    }

    target_url = url
    # 若配置的是 YouTube 频道主页（非 feeds/videos.xml），先发现标准公开 RSS 地址
    if "youtube.com/" in url and "feeds/videos.xml" not in url:
        page_resp = await client.get(url, headers=headers, follow_redirects=True)
        page_resp.raise_for_status()
        discovered = discover_youtube_rss_url(page_resp.text)
        if not discovered:
            raise ValueError(f"未在公开页面找到 YouTube RSS 链接：{url}")
        target_url = discovered

    resp = await client.get(target_url, headers=headers, follow_redirects=True)
    resp.raise_for_status()
    return parse_rss_entries(resp.text, feed_name=name, feed_kind=kind)


async def run_starter_story_tracker(
    data_dir: Path,
    *,
    top_n: Optional[int] = None,
    feeds: Optional[List[Dict[str, Any]]] = None,
    proxy: Optional[str] = None,
    http_client: Optional[httpx.AsyncClient] = None,
) -> Dict[str, Any]:
    """执行一次 Starter Story Top N 公开 RSS 独立扫描并更新快照与健康日志。"""
    cfg = load_tracker_config(data_dir)["starter_story"]
    eff_top_n = int(top_n if top_n is not None else cfg.get("top_n", 15))
    eff_feeds = feeds if feeds is not None else list(cfg.get("feeds") or [])
    active_feeds = [f for f in eff_feeds if isinstance(f, dict) and f.get("enabled", True)]

    if not active_feeds:
        raise ValueError("未配置任何已启用的 Starter Story 公开 RSS 源")

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(proxy=proxy or None, timeout=25.0)
    try:
        all_items: List[Dict[str, Any]] = []
        errors: Dict[str, str] = {}

        for feed in active_feeds:
            name = str(feed.get("name") or feed.get("url") or "RSS")
            try:
                fetched = await _fetch_single_feed(feed, client)
                all_items.extend(fetched)
            except Exception as exc:
                errors[name] = f"{type(exc).__name__}: {exc}"

        if not all_items and errors:
            record_tracker_health(
                data_dir,
                "Starter Story Top N",
                "failure",
                0,
                error="; ".join(f"{k}: {v}" for k, v in errors.items()),
                failures=errors,
            )
            raise RuntimeError(f"Starter Story 公开 RSS 抓取全部失败：{errors}")

        # 按 URL / 归一化标题去重，并按发布时间倒序取前 Top N
        deduped: List[Dict[str, Any]] = []
        seen_keys: set[str] = set()
        for item in all_items:
            key = item["url"].rstrip("/").lower()
            if key in seen_keys:
                continue
            seen_keys.add(key)
            deduped.append(item)

        deduped.sort(key=lambda it: str(it.get("published_at") or ""), reverse=True)
        top_items = deduped[:eff_top_n]

        snapshot = save_snapshot(
            data_dir,
            "starter-story",
            top_items,
            params={
                "top_n": eff_top_n,
                "feeds": [f.get("name") or f.get("url") for f in active_feeds],
            },
            errors=errors,
        )

        status = "partial_failure" if errors else ("success" if top_items else "empty")
        record_tracker_health(
            data_dir,
            "Starter Story Top N",
            status,
            len(top_items),
            failures=errors or None,
        )
        return snapshot
    finally:
        if owns_client:
            await client.aclose()
