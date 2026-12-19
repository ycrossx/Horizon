"""GitHub Top N 独立追踪器（不调用 LLM）。

抓取 GitHub Trending 页面热门项目，并结合 GitHub REST API 与 README 原始内容
提取丰富结构化信息（官方描述、README 核心介绍、特性亮点列表、官网链接、
开源协议、创建时间、Topic 标签、Star/Fork/今日增量），与上次快照做排名 Diff，
持久化到 ``data/trackers/github-top.json``。
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple
from bs4 import BeautifulSoup
import httpx

from ..health import record_tracker_health
from .store import load_tracker_config, save_snapshot


_INT_RE = re.compile(r"[\d,]+")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_MD_BADGE_LINK_RE = re.compile(r"\[\s*!\[[^\]]*\]\([^)]+\)\s*\]\([^)]+\)")
_MD_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_BULLET_RE = re.compile(r"^\s*(?:[-*+•]|\d+\.)\s+(.+)$")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*$")

_FEATURE_HEADING_KEYWORDS = (
    "feature",
    "highlight",
    "capability",
    "capabilities",
    "why ",
    "what ",
    "overview",
    "特性",
    "亮点",
    "功能",
    "特点",
    "简介",
)
_SKIP_HEADING_KEYWORDS = (
    "install",
    "setup",
    "quick start",
    "quickstart",
    "getting started",
    "usage",
    "license",
    "contribut",
    "acknowledg",
    "citation",
    "changelog",
    "star history",
    "table of contents",
    "安装",
    "快速开始",
    "许可证",
    "贡献",
)


def _parse_int(text: str) -> Optional[int]:
    match = _INT_RE.search(text or "")
    if not match:
        return None
    try:
        return int(match.group(0).replace(",", ""))
    except ValueError:
        return None


def _clean_markdown_line(text: str) -> str:
    """清理单行 Markdown 语法（去徽章、图片、HTML 标签，保留可读文字）。"""
    s = _MD_BADGE_LINK_RE.sub("", text)
    s = _MD_IMAGE_RE.sub("", s)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _HTML_TAG_RE.sub(" ", s)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def extract_readme_summary(
    readme_text: str,
    *,
    max_intro_chars: int = 520,
    max_highlights: int = 5,
) -> Tuple[str, List[str]]:
    """从 README Markdown 文本中无 LLM 提取核心介绍与特性亮点列表。

    Returns:
        (readme_intro, highlights)
    """
    if not readme_text or not readme_text.strip():
        return "", []

    # 移除代码块，避免命令/代码片段混入自然语言简介
    cleaned_doc = _MD_CODE_BLOCK_RE.sub("\n", readme_text)

    intro_paragraphs: List[str] = []
    feature_bullets: List[str] = []
    fallback_bullets: List[str] = []

    current_heading = ""
    in_feature_section = False
    in_skip_section = False
    para_buf: List[str] = []

    def _flush_para() -> None:
        if not para_buf:
            return
        joined = _clean_markdown_line(" ".join(para_buf))
        para_buf.clear()
        # 过滤太短或纯徽章/分隔线/目录行
        if len(joined) < 28:
            return
        if joined.lower().startswith(("http://", "https://", "table of contents")):
            return
        if not in_skip_section and len(intro_paragraphs) < 3:
            intro_paragraphs.append(joined)

    for raw_line in cleaned_doc.splitlines():
        line = raw_line.strip()
        if not line:
            _flush_para()
            continue

        # 跳过纯分隔线或表格行
        if re.fullmatch(r"[-=*_]{3,}", line) or (line.startswith("|") and line.endswith("|")):
            _flush_para()
            continue

        heading_match = _HEADING_RE.match(line)
        if heading_match:
            _flush_para()
            current_heading = _clean_markdown_line(heading_match.group(1)).lower()
            in_skip_section = any(k in current_heading for k in _SKIP_HEADING_KEYWORDS)
            in_feature_section = (
                not in_skip_section
                and any(k in current_heading for k in _FEATURE_HEADING_KEYWORDS)
            )
            continue

        bullet_match = _BULLET_RE.match(raw_line)
        if bullet_match:
            _flush_para()
            if in_skip_section:
                continue
            item_text = _clean_markdown_line(bullet_match.group(1))
            if 12 <= len(item_text) <= 200:
                if in_feature_section and len(feature_bullets) < max_highlights:
                    feature_bullets.append(item_text)
                elif len(fallback_bullets) < max_highlights:
                    fallback_bullets.append(item_text)
            continue

        # 跳过纯 HTML 容器/图片行或纯徽章行
        cleaned_single = _clean_markdown_line(line)
        if not cleaned_single:
            continue
        if line.startswith(">"):
            cleaned_single = _clean_markdown_line(line.lstrip("> "))
            if len(cleaned_single) >= 24 and not in_skip_section and len(intro_paragraphs) < 3:
                intro_paragraphs.append(cleaned_single)
            continue

        para_buf.append(line)

    _flush_para()

    intro = "\n\n".join(intro_paragraphs).strip()
    if len(intro) > max_intro_chars:
        intro = intro[: max_intro_chars - 3].rstrip() + "..."

    highlights = feature_bullets if feature_bullets else fallback_bullets
    return intro, highlights[:max_highlights]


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
                "readme_intro": "",
                "highlights": [],
                "homepage": "",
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
                    "license": "",
                    "open_issues": None,
                    "created_at": None,
                },
                "tags": [language] if language else [],
                "source_label": f"GitHub Trending ({since})",
            }
        )
    return items


async def _fetch_readme_raw(
    repo_id: str,
    default_branch: Optional[str],
    client: httpx.AsyncClient,
) -> str:
    """直接从 raw.githubusercontent.com 拉取 README.md（不消耗 GitHub API 限额）。"""
    branches = [default_branch] if default_branch else ["HEAD", "main", "master"]
    filenames = ("README.md", "readme.md", "README.MD")
    for branch in branches:
        if not branch:
            continue
        for fname in filenames:
            raw_url = f"https://raw.githubusercontent.com/{repo_id}/{branch}/{fname}"
            try:
                resp = await client.get(raw_url, timeout=12.0, follow_redirects=True)
                if resp.status_code == 200 and resp.text.strip():
                    return resp.text
            except Exception:
                continue
    return ""


async def _enrich_with_github_api_and_readme(
    items: List[Dict[str, Any]],
    client: httpx.AsyncClient,
) -> Dict[str, str]:
    """并发补充 GitHub API 详细元数据与 README 核心介绍/亮点（限流时优雅降级）。"""
    token = os.getenv("GITHUB_TOKEN", "").strip()
    api_headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Horizon-GitHub-Tracker",
    }
    if token:
        api_headers["Authorization"] = f"Bearer {token}"

    sem = asyncio.Semaphore(5)
    errors: Dict[str, str] = {}

    async def _fetch_one(item: Dict[str, Any]) -> None:
        repo_id = item["id"]
        default_branch: Optional[str] = None
        async with sem:
            # 1. GitHub REST API 补充元数据
            try:
                resp = await client.get(
                    f"https://api.github.com/repos/{repo_id}",
                    headers=api_headers,
                    timeout=12.0,
                    follow_redirects=True,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict):
                        if data.get("description") and not item.get("description"):
                            item["description"] = str(data["description"]).strip()
                        if data.get("homepage"):
                            hp = str(data["homepage"]).strip()
                            if hp.startswith(("http://", "https://")):
                                item["homepage"] = hp
                        if data.get("stargazers_count") is not None:
                            item["metrics"]["stars"] = int(data["stargazers_count"])
                        if data.get("forks_count") is not None:
                            item["metrics"]["forks"] = int(data["forks_count"])
                        if data.get("open_issues_count") is not None:
                            item["metrics"]["open_issues"] = int(data["open_issues_count"])
                        if data.get("language"):
                            item["metrics"]["language"] = str(data["language"])
                        if data.get("created_at"):
                            item["metrics"]["created_at"] = str(data["created_at"])
                            item["published_at"] = str(data["created_at"])
                        if data.get("pushed_at") or data.get("updated_at"):
                            item["updated_at"] = data.get("pushed_at") or data.get("updated_at")
                        lic = data.get("license")
                        if isinstance(lic, dict) and lic.get("spdx_id") and lic["spdx_id"] != "NOASSERTION":
                            item["metrics"]["license"] = str(lic["spdx_id"])
                        topics = data.get("topics")
                        if isinstance(topics, list) and topics:
                            item["tags"] = [str(t) for t in topics[:8]]
                        if data.get("default_branch"):
                            default_branch = str(data["default_branch"])
                elif resp.status_code != 403:
                    errors[repo_id] = f"GitHub API HTTP {resp.status_code}"
            except Exception as exc:
                errors[repo_id] = f"{type(exc).__name__}: {exc}"

            # 2. 拉取 README 原文并提炼核心介绍与特性亮点（不占 API 配额）
            readme_text = await _fetch_readme_raw(repo_id, default_branch, client)
            if readme_text:
                intro, highlights = extract_readme_summary(readme_text)
                if intro:
                    item["readme_intro"] = intro
                if highlights:
                    item["highlights"] = highlights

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
            api_errors = await _enrich_with_github_api_and_readme(items, client)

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
