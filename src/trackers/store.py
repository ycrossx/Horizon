"""独立追踪器配置、快照持久化与排名变化对比（Diff）。"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from .._file_utils import _atomic_write_text


TRACKERS_DIR_NAME = "trackers"
TRACKERS_CONFIG_FILE = "config.json"

DEFAULT_TRACKER_CONFIG: Dict[str, Any] = {
    "github": {
        "top_n": 20,
        "since": "daily",  # daily | weekly | monthly
        "language": "",
        "enrich_api": True,
    },
    "starter_story": {
        "top_n": 15,
        "feeds": [
            {
                "name": "Starter Story YouTube",
                "url": "https://www.youtube.com/@starterstory",
                "kind": "youtube",
                "enabled": True,
            }
        ],
    },
    "product_hunt": {
        "top_n": 20,
        "feed_url": "https://www.producthunt.com/feed",
    },
}


def get_trackers_dir(data_dir: Path) -> Path:
    return Path(data_dir) / TRACKERS_DIR_NAME


def get_tracker_config_path(data_dir: Path) -> Path:
    return get_trackers_dir(data_dir) / TRACKERS_CONFIG_FILE


def get_snapshot_path(data_dir: Path, tracker_name: str) -> Path:
    safe_name = tracker_name.strip().lower().replace("_", "-")
    if safe_name not in {"github", "starter-story", "product-hunt"}:
        raise ValueError(f"不支持的追踪器名称：{tracker_name}")
    return get_trackers_dir(data_dir) / f"{safe_name}-top.json"


def load_tracker_config(data_dir: Path) -> Dict[str, Any]:
    """读取追踪器配置，缺失字段自动用默认值补全。"""
    cfg = copy.deepcopy(DEFAULT_TRACKER_CONFIG)
    path = get_tracker_config_path(data_dir)
    if not path.exists():
        return cfg
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return cfg
    if not isinstance(loaded, dict):
        return cfg

    if isinstance(loaded.get("github"), dict):
        cfg["github"].update(loaded["github"])
    if isinstance(loaded.get("starter_story"), dict):
        cfg["starter_story"].update(loaded["starter_story"])
    if isinstance(loaded.get("product_hunt"), dict):
        cfg["product_hunt"].update(loaded["product_hunt"])
    return cfg


def save_tracker_config(data_dir: Path, patch: Dict[str, Any]) -> Dict[str, Any]:
    """合并校验并原子保存追踪器配置。"""
    cfg = load_tracker_config(data_dir)

    if isinstance(patch.get("github"), dict):
        gh = patch["github"]
        if "top_n" in gh:
            top_n = int(gh["top_n"])
            if not (1 <= top_n <= 100):
                raise ValueError("GitHub Top N 必须在 1 到 100 之间")
            cfg["github"]["top_n"] = top_n
        if "since" in gh:
            since = str(gh["since"]).strip().lower()
            if since not in {"daily", "weekly", "monthly"}:
                raise ValueError("GitHub 周期仅支持 daily / weekly / monthly")
            cfg["github"]["since"] = since
        if "language" in gh:
            cfg["github"]["language"] = str(gh["language"] or "").strip()
        if "enrich_api" in gh:
            cfg["github"]["enrich_api"] = bool(gh["enrich_api"])

    if isinstance(patch.get("starter_story"), dict):
        ss = patch["starter_story"]
        if "top_n" in ss:
            top_n = int(ss["top_n"])
            if not (1 <= top_n <= 100):
                raise ValueError("Starter Story Top N 必须在 1 到 100 之间")
            cfg["starter_story"]["top_n"] = top_n
        if "feeds" in ss and isinstance(ss["feeds"], list):
            cleaned_feeds: List[Dict[str, Any]] = []
            for feed in ss["feeds"]:
                if not isinstance(feed, dict):
                    continue
                url = str(feed.get("url") or "").strip()
                if not url:
                    continue
                if not (url.startswith("https://") or url.startswith("http://")):
                    raise ValueError(f"RSS 地址必须以 http:// 或 https:// 开头：{url}")
                cleaned_feeds.append(
                    {
                        "name": str(feed.get("name") or url).strip(),
                        "url": url,
                        "kind": str(feed.get("kind") or "rss").strip().lower(),
                        "enabled": bool(feed.get("enabled", True)),
                    }
                )
            if cleaned_feeds:
                cfg["starter_story"]["feeds"] = cleaned_feeds

    if isinstance(patch.get("product_hunt"), dict):
        ph = patch["product_hunt"]
        if "top_n" in ph:
            top_n = int(ph["top_n"])
            if not (1 <= top_n <= 100):
                raise ValueError("Product Hunt Top N 必须在 1 到 100 之间")
            cfg["product_hunt"]["top_n"] = top_n
        if "feed_url" in ph and str(ph["feed_url"]).strip():
            f_url = str(ph["feed_url"]).strip()
            if not f_url.startswith(("http://", "https://")):
                raise ValueError(f"Product Hunt RSS 地址必须以 http:// 或 https:// 开头：{f_url}")
            cfg["product_hunt"]["feed_url"] = f_url

    path = get_tracker_config_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(path, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    return cfg


def load_snapshot(data_dir: Path, tracker_name: str) -> Optional[Dict[str, Any]]:
    """读取指定追踪器最近一次快照，不存在或损坏时返回 None。"""
    path = get_snapshot_path(data_dir, tracker_name)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def compute_rank_diff(
    current_items: List[Dict[str, Any]],
    previous_snapshot: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """对比上次快照计算每条目的新上榜状态与排名变化。"""
    prev_ranks: Dict[str, int] = {}
    if previous_snapshot and isinstance(previous_snapshot.get("items"), list):
        for idx, item in enumerate(previous_snapshot["items"], 1):
            if isinstance(item, dict) and item.get("id"):
                prev_ranks[str(item["id"])] = int(item.get("rank") or idx)

    result: List[Dict[str, Any]] = []
    for rank, raw in enumerate(current_items, 1):
        item = dict(raw)
        item["rank"] = rank
        item_id = str(item.get("id") or "")
        if item_id not in prev_ranks:
            item["prev_rank"] = None
            item["rank_delta"] = None
            item["status"] = "new"
        else:
            prev_rank = prev_ranks[item_id]
            delta = prev_rank - rank  # 正数表示排名上升
            item["prev_rank"] = prev_rank
            item["rank_delta"] = delta
            if delta > 0:
                item["status"] = "up"
            elif delta < 0:
                item["status"] = "down"
            else:
                item["status"] = "same"
        result.append(item)
    return result


def save_snapshot(
    data_dir: Path,
    tracker_name: str,
    items: List[Dict[str, Any]],
    *,
    params: Optional[Dict[str, Any]] = None,
    errors: Optional[Dict[str, str]] = None,
    updated_at: Optional[str] = None,
) -> Dict[str, Any]:
    """与历史快照做 Diff 并原子写入最新快照。"""
    previous = load_snapshot(data_dir, tracker_name)
    diffed_items = compute_rank_diff(items, previous)
    new_count = sum(1 for item in diffed_items if item.get("status") == "new")

    snapshot: Dict[str, Any] = {
        "tracker": tracker_name,
        "updated_at": updated_at or datetime.now(timezone.utc).isoformat(),
        "params": params or {},
        "item_count": len(diffed_items),
        "new_count": new_count,
        "items": diffed_items,
        "errors": errors or {},
    }
    path = get_snapshot_path(data_dir, tracker_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(path, json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n")
    return snapshot
