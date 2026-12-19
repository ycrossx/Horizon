"""GitHub Top N 与 Starter Story Top N 独立追踪器单测。"""

import asyncio
from pathlib import Path
import httpx
import pytest

from src.health import summarize_health
from src.trackers.github_top import (
    extract_readme_summary,
    parse_github_trending_html,
    run_github_tracker,
)
from src.trackers.starter_story import (
    discover_youtube_rss_url,
    parse_rss_entries,
    run_starter_story_tracker,
)
from src.trackers.store import (
    compute_rank_diff,
    load_snapshot,
    load_tracker_config,
    save_tracker_config,
)


SAMPLE_GITHUB_HTML = """
<html><body>
<article class="Box-row">
  <h2><a href="/acme/awesome-ai">acme / awesome-ai</a></h2>
  <p>An open source AI toolkit.</p>
  <span itemprop="programmingLanguage">Python</span>
  <a href="/acme/awesome-ai/stargazers">12,345</a>
  <a href="/acme/awesome-ai/forks">890</a>
  <span class="d-inline-block float-sm-right">450 stars today</span>
</article>
<article class="Box-row">
  <h2><a href="/beta/fast-db">beta / fast-db</a></h2>
  <p>Ultra fast embedded DB.</p>
  <span itemprop="programmingLanguage">Rust</span>
  <a href="/beta/fast-db/stargazers">5,678</a>
  <span class="d-inline-block float-sm-right">120 stars today</span>
</article>
</body></html>
"""

SAMPLE_YOUTUBE_PAGE = """
<html><head>
<link rel="alternate" type="application/rss+xml" title="RSS"
      href="https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890abcdef" />
</head><body></body></html>
"""

SAMPLE_YOUTUBE_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
  <title>Starter Story</title>
  <entry>
    <id>yt:video:abc1</id>
    <title>How He Built a $50K/mo Micro-SaaS Solo</title>
    <link rel="alternate" href="https://www.youtube.com/watch?v=abc1"/>
    <author><name>Starter Story</name></author>
    <published>2026-12-19T01:00:00+00:00</published>
    <summary>&lt;p&gt;Case study of a solo founder building a profitable SaaS.&lt;/p&gt;</summary>
  </entry>
  <entry>
    <id>yt:video:abc2</id>
    <title>Inside a $1M/yr Browser Extension</title>
    <link rel="alternate" href="https://www.youtube.com/watch?v=abc2"/>
    <author><name>Starter Story</name></author>
    <published>2026-12-18T12:00:00+00:00</published>
    <summary>How a simple Chrome extension scaled globally.</summary>
  </entry>
</feed>
"""


def test_parse_github_trending_and_diff() -> None:
    items = parse_github_trending_html(SAMPLE_GITHUB_HTML, top_n=10, since="daily")
    assert len(items) == 2
    assert items[0]["id"] == "acme/awesome-ai"
    assert items[0]["metrics"]["stars"] == 12345
    assert items[0]["metrics"]["stars_delta"] == 450
    assert items[0]["metrics"]["language"] == "Python"

    # 模拟上期快照：beta/fast-db 原第 1，acme/awesome-ai 原第 2
    prev = {
        "items": [
            {"id": "beta/fast-db", "rank": 1},
            {"id": "acme/awesome-ai", "rank": 2},
        ]
    }
    diffed = compute_rank_diff(items, prev)
    assert diffed[0]["status"] == "up"
    assert diffed[0]["rank_delta"] == 1
    assert diffed[1]["status"] == "down"
    assert diffed[1]["rank_delta"] == -1


def test_extract_readme_summary_filters_badges_and_code() -> None:
    sample_readme = """
# Awesome AI Toolkit
[![Build](https://img.shields.io/badge/build-passing-green)](https://ci.example.com)

Awesome AI Toolkit is a lightweight local-first framework for orchestrating autonomous agents on consumer hardware with zero external cloud dependencies.

```bash
pip install awesome-ai
```

## Key Features
- **Fast Local Execution**: Runs quantized models smoothly on laptops and home servers.
- **Modular Plugins**: Drop-in support for custom tools, RSS feeds, and web dashboards.

## Installation
- Should be skipped because it is under Installation.
"""
    intro, highlights = extract_readme_summary(sample_readme)
    assert "lightweight local-first framework" in intro
    assert "pip install" not in intro
    assert "img.shields.io" not in intro
    assert len(highlights) == 2
    assert any("Fast Local Execution" in h for h in highlights)
    assert all("Installation" not in h for h in highlights)


def test_run_github_tracker_with_mock_http(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "github.com/trending" in str(request.url):
            return httpx.Response(200, text=SAMPLE_GITHUB_HTML)
        if "api.github.com/repos/acme/awesome-ai" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "stargazers_count": 12400,
                    "forks_count": 900,
                    "homepage": "https://awesome-ai.dev",
                    "license": {"spdx_id": "MIT"},
                    "created_at": "2025-05-01T00:00:00Z",
                    "default_branch": "main",
                    "topics": ["ai", "llm"],
                    "pushed_at": "2026-12-19T02:00:00Z",
                },
            )
        if "raw.githubusercontent.com/acme/awesome-ai/main/README.md" in str(request.url):
            return httpx.Response(
                200,
                text=(
                    "# Awesome AI\n\n"
                    "A comprehensive open-source toolkit designed for building fast local AI pipelines on home servers.\n\n"
                    "## Features\n"
                    "- Zero cloud lock-in with full local privacy.\n"
                    "- Native support for streaming outputs and structured extraction.\n"
                ),
            )
        return httpx.Response(403, json={"message": "rate limit"})

    async def _run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await run_github_tracker(
                tmp_path, top_n=2, since="daily", enrich_api=True, http_client=client
            )

    snap = asyncio.run(_run())

    assert snap["item_count"] == 2
    assert snap["new_count"] == 2
    assert snap["items"][0]["metrics"]["stars"] == 12400
    assert snap["items"][0]["metrics"]["license"] == "MIT"
    assert snap["items"][0]["homepage"] == "https://awesome-ai.dev"
    assert snap["items"][0]["tags"] == ["ai", "llm"]
    assert "comprehensive open-source toolkit" in snap["items"][0]["readme_intro"]
    assert len(snap["items"][0]["highlights"]) == 2
    # 第二个项目 403 限流时应优雅降级保留 HTML 数据
    assert snap["items"][1]["metrics"]["stars"] == 5678
    assert load_snapshot(tmp_path, "github") is not None


def test_run_starter_story_tracker_discovers_youtube_rss(tmp_path: Path) -> None:
    assert (
        discover_youtube_rss_url(SAMPLE_YOUTUBE_PAGE)
        == "https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890abcdef"
    )
    entries = parse_rss_entries(SAMPLE_YOUTUBE_ATOM, feed_name="Starter Story YouTube", feed_kind="youtube")
    assert len(entries) == 2
    assert "Case study of a solo founder" in entries[0]["description"]

    def handler(request: httpx.Request) -> httpx.Response:
        if "@starterstory" in str(request.url):
            return httpx.Response(200, text=SAMPLE_YOUTUBE_PAGE)
        if "feeds/videos.xml" in str(request.url):
            return httpx.Response(200, text=SAMPLE_YOUTUBE_ATOM)
        return httpx.Response(404)

    async def _run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await run_starter_story_tracker(tmp_path, top_n=1, http_client=client)

    snap = asyncio.run(_run())

    assert snap["item_count"] == 1
    assert snap["items"][0]["title"] == "How He Built a $50K/mo Micro-SaaS Solo"
    assert snap["items"][0]["status"] == "new"

    health = summarize_health(tmp_path)
    assert health["total_runs"] == 1


def test_tracker_config_validation_and_persistence(tmp_path: Path) -> None:
    cfg = load_tracker_config(tmp_path)
    assert cfg["github"]["top_n"] == 20
    assert cfg["starter_story"]["top_n"] == 15

    saved = save_tracker_config(
        tmp_path,
        {"github": {"top_n": 30, "since": "weekly"}, "starter_story": {"top_n": 10}},
    )
    assert saved["github"]["top_n"] == 30
    assert saved["github"]["since"] == "weekly"
    assert saved["starter_story"]["top_n"] == 10

    with pytest.raises(ValueError):
        save_tracker_config(tmp_path, {"github": {"top_n": 0}})
