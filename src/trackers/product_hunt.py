"""Product Hunt Top N 独立追踪器（不调用 LLM）。

支持双数据源策略（均完全走官方公开渠道，零反爬绕过）：
1. 若 `.env` 中配置了 `PRODUCTHUNT_TOKEN`，优先调用官方 GraphQL API v2，
   获取精准 Upvotes、评论数、完整产品介绍、官网链接与 Topic 标签；
2. 未配置 Token 或 API 异常时，自动使用官方公开 Atom RSS
   （``https://www.producthunt.com/feed``），零配置即可稳定运行。
"""

from __future__ import annotations

from calendar import timegm
from datetime import datetime, timezone
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
from bs4 import BeautifulSoup
import feedparser
import httpx

from ..health import record_tracker_health
from .store import load_tracker_config, save_snapshot


DEFAULT_PH_FEED_URL = "https://www.producthunt.com/feed"
PH_GRAPHQL_URL = "https://api.producthunt.com/v2/api/graphql"

_PH_GRAPHQL_QUERY = """
query TopPosts($first: Int!) {
  posts(first: $first, order: VOTES) {
    edges {
      node {
        id
        name
        tagline
        description
        url
        website
        votesCount
        commentsCount
        createdAt
        topics(first: 5) {
          edges {
            node {
              name
            }
          }
        }
        makers {
          name
        }
      }
    }
  }
}
"""


def _clean_html_text(raw: str, max_len: int = 360) -> str:
    if not raw:
        return ""
    soup = BeautifulSoup(raw, "html.parser")
    # 移除 Product Hunt RSS 末尾常见的 Discussion / Link 冗余导航
    for a in soup.find_all("a"):
        txt = a.get_text(" ", strip=True).lower()
        if txt in {"discussion", "link", "comments"}:
            a.decompose()
    text = soup.get_text(" ", strip=True)
    text = re.sub(r"\s*\|\s*$", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 3].rstrip() + "..."
    return text


def _entry_published_iso(entry: Any) -> Optional[str]:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        try:
            return datetime.fromtimestamp(timegm(parsed), tz=timezone.utc).isoformat()
        except Exception:
            pass
    raw = entry.get("published") or entry.get("updated")
    return str(raw) if raw else None


def parse_product_hunt_rss(xml_text: str, *, top_n: int = 20) -> List[Dict[str, Any]]:
    """解析 Product Hunt 官方公开 Atom RSS 为统一追踪条目列表。"""
    parsed = feedparser.parse(xml_text)
    items: List[Dict[str, Any]] = []
    seen: set[str] = set()

    for entry in parsed.entries or []:
        title = str(entry.get("title") or "").strip()
        link = str(entry.get("link") or "").strip()
        if not title or not link:
            continue
        norm_link = link.rstrip("/").lower()
        if norm_link in seen:
            continue
        seen.add(norm_link)

        entry_id = str(entry.get("id") or link).strip()
        raw_desc = entry.get("summary") or entry.get("description") or ""
        if not raw_desc and entry.get("content"):
            first_c = entry["content"][0]
            raw_desc = first_c.get("value", "") if isinstance(first_c, dict) else ""
        description = _clean_html_text(str(raw_desc))
        published_at = _entry_published_iso(entry)
        author = str(entry.get("author") or "").strip()

        items.append(
            {
                "id": entry_id,
                "title": title,
                "url": link,
                "homepage": "",
                "description": description,
                "readme_intro": "",
                "highlights": [],
                "author": author,
                "published_at": published_at,
                "updated_at": published_at,
                "metrics": {
                    "votes": None,
                    "comments": None,
                    "source_mode": "rss",
                },
                "tags": ["Product Hunt"],
                "source_label": "Product Hunt RSS",
            }
        )
        if len(items) >= top_n:
            break
    return items


async def _fetch_via_graphql(
    token: str,
    top_n: int,
    client: httpx.AsyncClient,
) -> List[Dict[str, Any]]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Horizon-ProductHunt-Tracker/1.0",
    }
    resp = await client.post(
        PH_GRAPHQL_URL,
        headers=headers,
        json={"query": _PH_GRAPHQL_QUERY, "variables": {"first": min(max(top_n, 1), 50)}},
        timeout=20.0,
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("errors"):
        raise RuntimeError(f"GraphQL error: {payload['errors']}")

    edges = (((payload.get("data") or {}).get("posts") or {}).get("edges")) or []
    items: List[Dict[str, Any]] = []
    for edge in edges[:top_n]:
        node = (edge or {}).get("node") or {}
        name = str(node.get("name") or "").strip()
        url = str(node.get("url") or "").strip()
        if not name or not url:
            continue
        tagline = str(node.get("tagline") or "").strip()
        full_desc = str(node.get("description") or "").strip()
        topics_edges = ((node.get("topics") or {}).get("edges")) or []
        topics = [
            str((t or {}).get("node", {}).get("name") or "").strip()
            for t in topics_edges
            if (t or {}).get("node", {}).get("name")
        ]
        makers = [
            str(m.get("name") or "").strip()
            for m in (node.get("makers") or [])
            if isinstance(m, dict) and m.get("name")
        ]
        items.append(
            {
                "id": str(node.get("id") or url),
                "title": name,
                "url": url,
                "homepage": str(node.get("website") or "").strip(),
                "description": tagline,
                "readme_intro": full_desc if full_desc and full_desc != tagline else "",
                "highlights": [],
                "author": ", ".join(makers[:3]),
                "published_at": node.get("createdAt"),
                "updated_at": node.get("createdAt"),
                "metrics": {
                    "votes": node.get("votesCount"),
                    "comments": node.get("commentsCount"),
                    "source_mode": "graphql",
                },
                "tags": topics or ["Product Hunt"],
                "source_label": "Product Hunt API",
            }
        )
    return items


async def run_product_hunt_tracker(
    data_dir: Path,
    *,
    top_n: Optional[int] = None,
    feed_url: Optional[str] = None,
    proxy: Optional[str] = None,
    http_client: Optional[httpx.AsyncClient] = None,
) -> Dict[str, Any]:
    """执行一次 Product Hunt Top N 独立扫描并更新快照与健康日志。"""
    cfg = load_tracker_config(data_dir)["product_hunt"]
    eff_top_n = int(top_n if top_n is not None else cfg.get("top_n", 20))
    eff_feed = str(feed_url or cfg.get("feed_url") or DEFAULT_PH_FEED_URL).strip()
    token = os.getenv("PRODUCTHUNT_TOKEN", "").strip()

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(proxy=proxy or None, timeout=25.0)
    try:
        items: List[Dict[str, Any]] = []
        errors: Dict[str, str] = {}
        mode_used = "rss"

        if token:
            try:
                items = await _fetch_via_graphql(token, eff_top_n, client)
                mode_used = "graphql"
            except Exception as exc:
                errors["graphql"] = f"{type(exc).__name__}: {exc}"

        if not items:
            headers = {
                "User-Agent": "Horizon-ProductHunt-Tracker/1.0 (+public-rss)",
                "Accept": "application/atom+xml, application/rss+xml, application/xml, text/xml",
            }
            try:
                resp = await client.get(eff_feed, headers=headers, follow_redirects=True)
                resp.raise_for_status()
                items = parse_product_hunt_rss(resp.text, top_n=eff_top_n)
                mode_used = "rss"
            except Exception as exc:
                err = f"{type(exc).__name__}: {exc}"
                errors["rss"] = err
                record_tracker_health(
                    data_dir,
                    "Product Hunt Top N",
                    "failure",
                    0,
                    error=err,
                    failures=errors,
                )
                raise RuntimeError(f"Product Hunt 抓取失败：{err}") from exc

        snapshot = save_snapshot(
            data_dir,
            "product-hunt",
            items,
            params={"top_n": eff_top_n, "mode": mode_used, "feed_url": eff_feed},
            errors=errors,
        )
        status = "partial_failure" if errors else ("success" if items else "empty")
        record_tracker_health(
            data_dir,
            "Product Hunt Top N",
            status,
            len(items),
            failures=errors or None,
        )
        return snapshot
    finally:
        if owns_client:
            await client.aclose()
