"""GitHub Top N 独立追踪器（不调用 LLM）。

直接抓取 GitHub Trending 页面上的热门开源项目元数据，并可选调用
GitHub REST API 补充 Topic 标签、精确 Star 数与最近更新时间，
与上次快照对比生成新上榜/排名变化，持久化到 ``data/trackers/github-top.json``。
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
from bs4 import BeautifulSoup
import httpx

from ..health import record_tracker_health
from .store import load_tracker_config, save_snapshot


_INT_RE = re.compile(r"[\d,]+")


def _parse_int(text: str) -> Optional[int]:
    match = _INT_RE.search(text or "")
    if not match:
        return None
    try:
        return int(match.group(0).replace(",", ""))
    except ValueError:
        return None


def parse_github_trending_html(
    html: str,
    *,
    top_n: int = 20,
    since: str = "daily",
) -> List[Dict[str, Any]]:
    """解析 GitHub Trending HTML 页面为统一的追踪条目列表。"""
    soup = BeautifulSoup(html, "html.parser")
    items: List[Dict[str, Any]] = []

    for article in soup.select("article.Box-row")[:top_n]:
        link = article.select_one("h2 a")
        if not link:
            continue
        href = str(link.get("href") or "").strip()
        full_name = href.strip("/")
        if not full_name or "/" not in full_name:
            continue

        owner, repo = full_name.split("/", 1)
        desc_el = article.select_one("p")
        description = desc_el.get_text(" ", strip=True) if desc_el else ""

        lang_el = article.select_one('span[itemprop="programmingLanguage"]')
        language = lang_el.get_text(strip=True) if lang_el else ""

        stars_el = article.select_one('a[href$="/stargazers"]')
        stars_text = stars_el.get_text(" ", strip=True) if stars_el else ""
        stars_num = _parse_int(stars_text)

        forks_el = article.select_one('a[href$="/forks"]')
        forks_text = forks_el.get_text(" ", strip=True) if forks_el else ""
        forks_num = _parse_int(forks_text)

        today_el = article.select_one("span.d-inline-block.float-sm-right")
        stars_today = today_el.get_text(" ", strip=True) if today_el else ""
        stars_delta = _parse_int(stars_today)

        items.append(
            {
                "id": full_name,
                "title": full_name,
                "owner": owner,
                "repo": repo,
                "url": f"https://github.com/{full_name}",
                "description": description,
                "author": owner,
                "published_at": None,
                "updated_at": None,
                "metrics": {
                    "stars": stars_num,
                    "stars_text": stars_text,
                    "forks": forks_num,
                    "stars_today": stars_today,
                    "stars_delta": stars_delta,
                    "language": language,
                },
                "tags": [language] if language else [],
                "source_label": f"GitHub Trending ({since})",
            }
        )
    return items


async def _enrich_with_github_api(
    items: List[Dict[str, Any]],
    client: httpx.AsyncClient,
) -> Dict[str, str]:
    """并发调用 GitHub REST API 补充 topics / pushed_at / 精确 stars（限流时优雅降级）。"""
    token = os.getenv("GITHUB_TOKEN", "").strip()
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Horizon-GitHub-Tracker",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    sem = asyncio.Semaphore(5)
    errors: Dict[str, str] = {}

    async def _fetch_one(item: Dict[str, Any]) -> None:
        repo_id = item["id"]
        async with sem:
            try:
                resp = await client.get(
                    f"https://api.github.com/repos/{repo_id}",
                    headers=headers,
                    timeout=15.0,
                    follow_redirects=True,
                )
                if resp.status_code == 403:
                    # 触发匿名限流时静默降级，不记为致命错误
                    return
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:
                errors[repo_id] = f"{type(exc).__name__}: {exc}"
                return

        if isinstance(data, dict):
            if data.get("description") and not item.get("description"):
                item["description"] = str(data["description"]).strip()
            if data.get("stargazers_count") is not None:
                item["metrics"]["stars"] = int(data["stargazers_count"])
            if data.get("forks_count") is not None:
                item["metrics"]["forks"] = int(data["forks_count"])
            if data.get("language"):
                item["metrics"]["language"] = str(data["language"])
            if data.get("pushed_at") or data.get("updated_at"):
                item["updated_at"] = data.get("pushed_at") or data.get("updated_at")
            topics = data.get("topics")
            if isinstance(topics, list) and topics:
                item["tags"] = [str(t) for t in topics[:6]]

    await asyncio.gather(*(_fetch_one(it) for it in items[:25]))
    return errors


async def run_github_tracker(
    data_dir: Path,
    *,
    top_n: Optional[int] = None,
    since: Optional[str] = None,
    language: Optional[str] = None,
    enrich_api: Optional[bool] = None,
    proxy: Optional[str] = None,
    http_client: Optional[httpx.AsyncClient] = None,
) -> Dict[str, Any]:
    """执行一次 GitHub Top N 独立扫描并更新快照与健康日志。"""
    cfg = load_tracker_config(data_dir)["github"]
    eff_top_n = int(top_n if top_n is not None else cfg.get("top_n", 20))
    eff_since = str(since if since is not None else cfg.get("since", "daily")).strip().lower()
    eff_lang = str(language if language is not None else cfg.get("language", "")).strip().lstrip("/")
    eff_enrich = bool(enrich_api if enrich_api is not None else cfg.get("enrich_api", True))

    url = f"https://github.com/trending/{eff_lang}" if eff_lang else "https://github.com/trending"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,*/*",
    }

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(proxy=proxy or None, timeout=30.0)
    try:
        try:
            resp = await client.get(
                url,
                params={"since": eff_since},
                headers=headers,
                follow_redirects=True,
            )
            resp.raise_for_status()
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            record_tracker_health(data_dir, "GitHub Top N", "failure", 0, error=err)
            raise RuntimeError(f"GitHub Trending 抓取失败：{err}") from exc

        items = parse_github_trending_html(resp.text, top_n=eff_top_n, since=eff_since)
        api_errors: Dict[str, str] = {}
        if eff_enrich and items:
            api_errors = await _enrich_with_github_api(items, client)

        snapshot = save_snapshot(
            data_dir,
            "github",
            items,
            params={
                "top_n": eff_top_n,
                "since": eff_since,
                "language": eff_lang,
                "enrich_api": eff_enrich,
            },
            errors=api_errors,
        )
        status = "success" if items else "empty"
        record_tracker_health(
            data_dir,
            "GitHub Top N",
            status,
            len(items),
            failures=api_errors or None,
        )
        return snapshot
    finally:
        if owns_client:
            await client.aclose()
