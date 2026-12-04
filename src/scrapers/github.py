"""GitHub scraper implementation."""

import asyncio
import os
from datetime import datetime, timezone
from typing import List, Optional
from bs4 import BeautifulSoup
import httpx

from .base import BaseScraper, FetchResult
from ..models import ContentItem, SourceType, GitHubSourceConfig

class GitHubScraper(BaseScraper):
    """Scraper for GitHub events and releases."""

    def __init__(self, sources: List[GitHubSourceConfig], http_client: httpx.AsyncClient):
        """Initialize GitHub scraper.

        Args:
            sources: List of GitHub source configurations
            http_client: Shared async HTTP client
        """
        super().__init__({"sources": sources}, http_client)
        self.token = os.getenv("GITHUB_TOKEN")
        self.base_url = "https://api.github.com"

    def _get_headers(self) -> dict:
        """Get request headers with optional authentication.

        Returns:
            dict: HTTP headers
        """
        headers = {
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "Horizon-Aggregator"
        }
        if self.token:
            headers["Authorization"] = f"token {self.token}"
        return headers

    async def fetch(self, since: datetime) -> FetchResult:
        """Fetch GitHub content items.

        Args:
            since: Only fetch items published after this time

        Returns:
            FetchResult: Items and per-user/repository failures
        """
        result = FetchResult()
        sources = self.config["sources"]

        for source in sources:
            if not source.enabled:
                continue

            if source.type == "user_events" and source.username:
                await result.collect(source.username, self._fetch_user_events(source, since))
            elif source.type == "repo_releases" and source.owner and source.repo:
                await result.collect(f"{source.owner}/{source.repo}", self._fetch_repo_releases(source, since))
            elif source.type == "trending":
                label = f"trending:{source.language}" if source.language else "trending"
                await result.collect(label, self._fetch_trending(source))
            else:
                result.fail(source.username or source.repo or source.type, ValueError("Invalid GitHub source configuration"))

        return result

    async def _fetch_user_events(
        self,
        source: GitHubSourceConfig,
        since: datetime,
    ) -> List[ContentItem]:
        """Fetch public events for a user.

        Args:
            source: GitHub source configuration
            since: Only fetch events after this time

        Returns:
            List[ContentItem]: Event content items
        """
        url = f"{self.base_url}/users/{source.username}/events/public"
        items = []

        response = await self.client.get(url, headers=self._get_headers(), follow_redirects=True)
        response.raise_for_status()
        events = response.json()

        for event in events:
            created_at = datetime.fromisoformat(
                event["created_at"].replace("Z", "+00:00")
            )
            if created_at < since:
                continue
            if event["type"] not in {
                "PushEvent", "CreateEvent", "ReleaseEvent", "PublicEvent", "WatchEvent"
            }:
                continue
            item = self._parse_event(event, source)
            if item:
                items.append(item)

        return items

    def _parse_event(self, event: dict, source: GitHubSourceConfig) -> Optional[ContentItem]:
        """Parse GitHub event into ContentItem.

        Args:
            event: GitHub event data
            username: GitHub username

        Returns:
            Optional[ContentItem]: Parsed content item or None
        """
        event_type = event["type"]
        event_id = event["id"]
        created_at = datetime.fromisoformat(event["created_at"].replace("Z", "+00:00"))
        username = source.username

        repo_name = event["repo"]["name"]
        repo_url = f"https://github.com/{repo_name}"

        # Generate title and content based on event type
        if event_type == "PushEvent":
            payload = event["payload"]
            commits = payload.get("commits") or []
            if commits:
                title = f"{username} pushed {len(commits)} commit(s) to {repo_name}"
                content = "\n".join([c.get("message", "") for c in commits[:3]])
            else:
                # The public Events API no longer sends commits for PushEvent,
                # so don't report "0 commit(s)".
                ref = str(payload.get("ref") or "").removeprefix("refs/heads/")
                title = f"{username} pushed to {repo_name}" + (f" ({ref})" if ref else "")
                content = ""
        elif event_type == "CreateEvent":
            ref_type = event["payload"].get("ref_type", "repository")
            title = f"{username} created {ref_type} in {repo_name}"
            content = event["payload"].get("description", "")
        elif event_type == "ReleaseEvent":
            release = event["payload"].get("release", {})
            title = f"{username} released {release.get('tag_name', '')} in {repo_name}"
            content = release.get("body", "")
            repo_url = release.get("html_url", repo_url)
        elif event_type == "PublicEvent":
            title = f"{username} made {repo_name} public"
            content = ""
        elif event_type == "WatchEvent":
            title = f"{username} starred {repo_name}"
            content = ""
        else:
            return None

        return ContentItem(
            id=self._generate_id("github", "event", event_id),
            source_type=SourceType.GITHUB,
            title=title,
            url=repo_url,
            content=content,
            author=username,
            published_at=created_at,
            profile=source.profile,
            metadata={
                "event_type": event_type,
                "repo": repo_name,
                "category": source.category,
            }
        )

    async def _fetch_repo_releases(
        self,
        source: GitHubSourceConfig,
        since: datetime,
    ) -> List[ContentItem]:
        """Fetch releases for a repository.

        Args:
            source: GitHub source configuration
            since: Only fetch releases after this time

        Returns:
            List[ContentItem]: Release content items
        """
        owner, repo = source.owner, source.repo
        url = f"{self.base_url}/repos/{owner}/{repo}/releases"
        items = []

        response = await self.client.get(url, headers=self._get_headers(), follow_redirects=True)
        response.raise_for_status()
        releases = response.json()

        for release in releases:
            # Authenticated listings can include drafts without a publication date.
            if release.get("draft") or not release.get("published_at"):
                continue
            published_at = datetime.fromisoformat(
                release["published_at"].replace("Z", "+00:00")
            )
            if published_at < since:
                continue
            items.append(ContentItem(
                id=self._generate_id("github", "release", str(release["id"])),
                source_type=SourceType.GITHUB,
                title=f"{owner}/{repo} released {release['tag_name']}",
                url=release["html_url"],
                content=release.get("body", ""),
                author=release["author"]["login"],
                published_at=published_at,
                profile=source.profile,
                metadata={
                    "repo": f"{owner}/{repo}",
                    "tag": release["tag_name"],
                    "prerelease": release.get("prerelease", False),
                    "category": source.category,
                },
            ))

        return items

    async def _fetch_trending(self, source: GitHubSourceConfig) -> List[ContentItem]:
        """抓取 GitHub Trending 页面上的热门开源项目。"""
        lang = (source.language or "").strip().lstrip("/")
        base = f"https://github.com/trending/{lang}" if lang else "https://github.com/trending"
        params = {"since": source.since or "daily"}
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,*/*",
        }
        response = await self.client.get(
            base, params=params, headers=headers, follow_redirects=True
        )
        response.raise_for_status()

        soup = BeautifulSoup(response.text, "html.parser")
        now = datetime.now(timezone.utc)
        items: List[ContentItem] = []

        for rank, article in enumerate(soup.select("article.Box-row")[: source.fetch_limit], 1):
            link = article.select_one("h2 a")
            if not link:
                continue
            href = str(link.get("href") or "").strip()
            full_name = href.strip("/")
            if not full_name or "/" not in full_name:
                continue

            desc_el = article.select_one("p")
            description = desc_el.get_text(" ", strip=True) if desc_el else ""

            lang_el = article.select_one('span[itemprop="programmingLanguage"]')
            language = lang_el.get_text(strip=True) if lang_el else ""

            stars_el = article.select_one('a[href$="/stargazers"]')
            stars = stars_el.get_text(" ", strip=True) if stars_el else ""

            today_el = article.select_one("span.d-inline-block.float-sm-right")
            stars_today = today_el.get_text(" ", strip=True) if today_el else ""

            meta_parts = []
            if language:
                meta_parts.append(f"Language: {language}")
            if stars:
                meta_parts.append(f"Stars: {stars}")
            if stars_today:
                meta_parts.append(stars_today)

            content_lines = []
            if description:
                content_lines.append(description)
            if meta_parts:
                content_lines.append(" | ".join(meta_parts))

            title = f"{full_name} ({stars_today})" if stars_today else full_name
            owner = full_name.split("/", 1)[0]
            items.append(
                ContentItem(
                    id=self._generate_id("github", "trending", full_name),
                    source_type=SourceType.GITHUB,
                    title=title,
                    url=f"https://github.com/{full_name}",
                    content="\n\n".join(content_lines),
                    author=owner,
                    published_at=now,
                    profile=source.profile,
                    metadata={
                        "type": "trending",
                        "rank": rank,
                        "repo": full_name,
                        "language": language or None,
                        "stars": stars or None,
                        "stars_today": stars_today or None,
                        "since": source.since,
                        "category": source.category,
                    },
                )
            )

        await self._enrich_trending_readmes(items, headers)
        return items

    async def _enrich_trending_readmes(
        self, items: List[ContentItem], headers: dict
    ) -> None:
        """并发抓取 Trending 项目的 README 详细介绍并追加到正文。"""
        if not items:
            return
        sem = asyncio.Semaphore(5)

        async def _fetch_one(item: ContentItem) -> None:
            async with sem:
                try:
                    resp = await self.client.get(
                        str(item.url), headers=headers, follow_redirects=True
                    )
                    resp.raise_for_status()
                except Exception:
                    return
            soup = BeautifulSoup(resp.text, "html.parser")
            readme_el = soup.select_one("article.markdown-body")
            if not readme_el:
                return
            readme_text = readme_el.get_text("\n", strip=True)
            # 折叠连续空行并限制长度，保持可读性
            lines = [line.strip() for line in readme_text.splitlines() if line.strip()]
            cleaned = "\n".join(lines)
            if not cleaned:
                return
            if len(cleaned) > 2000:
                cleaned = cleaned[:1997] + "..."
            item.content = (
                f"{item.content}\n\n--- README ---\n{cleaned}"
                if item.content
                else cleaned
            )

        await asyncio.gather(*(_fetch_one(it) for it in items), return_exceptions=True)
