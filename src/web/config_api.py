"""Web 控制台安全配置读写模块。

职责：
1. 读取与原子更新 ``data/config.json``，写入前必须通过 Pydantic ``Config`` 严格校验。
2. 读取与原子更新 ``.env`` 中的白名单 API Key / 密钥（权限尝试设为 0600），
   前端永远只收到脱敏掩码（如 ``sk-12****ab90``），绝不把密钥写入 ``config.json``。
3. 支持从失效源诊断看板一键启用/禁用指定信息源。
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .._file_utils import _atomic_write_text
from ..models import AI_PROVIDER_DEFAULTS, AIProvider, Config


# 允许通过 Web 配置中心管理的环境变量白名单（按分组展示）
MANAGED_ENV_SPECS: List[Dict[str, str]] = [
    {"key": "OPENAI_API_KEY", "label": "OpenAI API Key", "group": "ai"},
    {"key": "ANTHROPIC_API_KEY", "label": "Anthropic API Key", "group": "ai"},
    {"key": "GOOGLE_API_KEY", "label": "Google Gemini API Key", "group": "ai"},
    {"key": "DEEPSEEK_API_KEY", "label": "DeepSeek API Key", "group": "ai"},
    {"key": "MINIMAX_API_KEY", "label": "MiniMax API Key", "group": "ai"},
    {"key": "DASHSCOPE_API_KEY", "label": "阿里云 DashScope API Key", "group": "ai"},
    {"key": "DOUBAO_API_KEY", "label": "火山引擎豆包 API Key", "group": "ai"},
    {"key": "ATLASCLOUD_API_KEY", "label": "AtlasCloud API Key", "group": "ai"},
    {"key": "AZURE_OPENAI_API_KEY", "label": "Azure OpenAI API Key", "group": "ai"},
    {"key": "AZURE_OPENAI_ENDPOINT", "label": "Azure OpenAI Endpoint", "group": "ai"},
    {"key": "LITELLM_API_KEY", "label": "LiteLLM API Key", "group": "ai"},
    {"key": "GITHUB_TOKEN", "label": "GitHub Token（提升 API 限额）", "group": "scraper"},
    {"key": "PRODUCTHUNT_TOKEN", "label": "Product Hunt Token（可选，获取精准点赞数）", "group": "scraper"},
    {"key": "HORIZON_WEBHOOK_URL", "label": "Webhook 推送地址", "group": "notify"},
    {"key": "APIFY_TOKEN", "label": "Apify Token（Twitter）", "group": "scraper"},
    {"key": "FIRECRAWL_API_KEY", "label": "Firecrawl API Key", "group": "extractor"},
    {"key": "OUTCRAWL_API_KEY", "label": "Outcrawl API Key", "group": "extractor"},
    {"key": "SPECSTREAM_API_KEY", "label": "SpecStream API Key", "group": "extractor"},
]

MANAGED_ENV_KEYS = frozenset(spec["key"] for spec in MANAGED_ENV_SPECS)

# 顶层单实例信息源：诊断展示名 -> config.sources 字段名
TOP_LEVEL_SOURCE_MAP: Dict[str, str] = {
    "Hacker News": "hackernews",
    "Reddit": "reddit",
    "Telegram": "telegram",
    "Twitter": "twitter",
    "OpenBB": "openbb",
    "GDELT": "gdelt",
    "Google News": "google_news",
}


def mask_secret(value: Optional[str]) -> str:
    """将密钥脱敏为前4后4掩码，短密钥全部掩码。"""
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "****"
    return f"{cleaned[:4]}****{cleaned[-4:]}"


def _parse_env_file(env_path: Path) -> Tuple[List[str], Dict[str, str]]:
    """解析 .env 原始行与当前键值对（保留注释与格式）。"""
    if not env_path.exists():
        return [], {}
    lines = env_path.read_text(encoding="utf-8").splitlines()
    values: Dict[str, str] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, raw_val = stripped.split("=", 1)
        key = key.strip()
        val = raw_val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        values[key] = val
    return lines, values


def _format_env_value(value: str) -> str:
    """安全格式化 .env 值，拒绝换行符注入。"""
    if "\n" in value or "\r" in value:
        raise ValueError("密钥值不能包含换行符")
    if any(ch in value for ch in (" ", "#", '"', "'", "\t")):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def get_masked_secrets(env_path: Path) -> List[Dict[str, Any]]:
    """返回白名单内密钥的脱敏状态，优先读取 .env 文件，回退到当前环境变量。"""
    _, file_values = _parse_env_file(env_path)
    items: List[Dict[str, Any]] = []
    for spec in MANAGED_ENV_SPECS:
        key = spec["key"]
        raw = file_values.get(key)
        if raw is None or raw == "":
            raw = os.getenv(key, "")
        configured = bool(raw.strip())
        items.append(
            {
                "key": key,
                "label": spec["label"],
                "group": spec["group"],
                "configured": configured,
                "masked": mask_secret(raw) if configured else "",
            }
        )
    return items


def update_env_secrets(
    env_path: Path,
    updates: Dict[str, Optional[str]],
    *,
    clear_keys: Iterable[str] = (),
) -> List[str]:
    """原子更新 .env 中的白名单密钥，跳过掩码值与空值，并尝试设置 0600 权限。

    Returns:
        实际发生变更的环境变量名列表。
    """
    clear_set = {k for k in clear_keys if k in MANAGED_ENV_KEYS}
    effective_updates: Dict[str, str] = {}

    for key, val in (updates or {}).items():
        if key not in MANAGED_ENV_KEYS:
            continue
        if key in clear_set:
            continue
        if val is None:
            continue
        cleaned = str(val).strip()
        # 空字符串或包含脱敏掩码 "****" 时跳过，防止前端误覆盖
        if not cleaned or "****" in cleaned:
            continue
        effective_updates[key] = _format_env_value(cleaned)

    if not effective_updates and not clear_set:
        return []

    lines, _ = _parse_env_file(env_path)
    new_lines: List[str] = []
    handled: set[str] = set()
    changed: List[str] = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            new_lines.append(line)
            continue
        key = stripped.split("=", 1)[0].strip()
        if key in clear_set:
            handled.add(key)
            changed.append(key)
            os.environ.pop(key, None)
            continue
        if key in effective_updates:
            new_lines.append(f"{key}={effective_updates[key]}")
            handled.add(key)
            changed.append(key)
            os.environ[key] = str(updates[key]).strip()
            continue
        new_lines.append(line)

    for key, formatted in effective_updates.items():
        if key not in handled:
            new_lines.append(f"{key}={formatted}")
            changed.append(key)
            os.environ[key] = str(updates[key]).strip()

    env_path.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(new_lines).rstrip("\n") + ("\n" if new_lines else "")
    _atomic_write_text(env_path, content)
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass
    return changed


def _discover_profile_ids(raw_config: Dict[str, Any], project_root: Path) -> List[str]:
    """收集可用板块 ID（来自 profiles 目录与当前 config.processing.profile_settings）。"""
    ids: set[str] = set()
    processing = raw_config.get("processing") or {}
    if isinstance(processing, dict):
        ps = processing.get("profile_settings") or {}
        if isinstance(ps, dict):
            ids.update(str(k) for k in ps.keys())
        profiles_dir = project_root / str(processing.get("profiles_dir") or "profiles")
        if profiles_dir.is_dir():
            for child in profiles_dir.iterdir():
                if child.is_dir() and (child / "profile.json").exists():
                    ids.add(child.name)
                elif child.is_file() and child.suffix == ".json":
                    ids.add(child.stem)
    if not ids:
        ids.update({"tech-news", "tech-blog", "finance-news", "politics-news"})
    return sorted(ids)


def load_raw_config(config_path: Path) -> Dict[str, Any]:
    """读取 data/config.json 原始字典。"""
    if not config_path.exists():
        raise FileNotFoundError(f"配置文件不存在：{config_path}")
    return json.loads(config_path.read_text(encoding="utf-8"))


def save_validated_config(config_path: Path, raw_config: Dict[str, Any]) -> Config:
    """用 Pydantic Config 严格校验后原子写回 data/config.json。"""
    validated = Config(**raw_config)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(raw_config, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_text(config_path, content)
    return validated


def build_config_view(
    config_path: Path,
    env_path: Path,
    project_root: Path,
) -> Dict[str, Any]:
    """构造供 Web 配置中心展示的结构化配置视图（不含任何明文密钥）。"""
    raw = load_raw_config(config_path)
    ai = raw.get("ai") or {}
    network = raw.get("network") or {}
    collection = raw.get("collection") or {}
    digest = raw.get("digest") or {}
    processing = raw.get("processing") or {}
    sources = raw.get("sources") or {}

    profile_ids = _discover_profile_ids(raw, project_root)
    raw_ps = processing.get("profile_settings") or {}
    profile_settings: Dict[str, Dict[str, Any]] = {}
    for pid in profile_ids:
        entry = raw_ps.get(pid) if isinstance(raw_ps.get(pid), dict) else {}
        profile_settings[pid] = {
            "threshold": entry.get("threshold"),
            "topic_dedup": entry.get("topic_dedup", True),
        }

    top_sources: List[Dict[str, Any]] = []
    for display_name, field_name in TOP_LEVEL_SOURCE_MAP.items():
        cfg = sources.get(field_name)
        top_sources.append(
            {
                "key": display_name,
                "field": field_name,
                "configured": cfg is not None,
                "enabled": bool(cfg.get("enabled", False)) if isinstance(cfg, dict) else False,
            }
        )

    rss_list: List[Dict[str, Any]] = []
    for idx, entry in enumerate(sources.get("rss") or []):
        if not isinstance(entry, dict):
            continue
        rss_list.append(
            {
                "index": idx,
                "name": entry.get("name") or f"RSS #{idx + 1}",
                "url": entry.get("url") or "",
                "category": entry.get("category") or "",
                "enabled": bool(entry.get("enabled", True)),
            }
        )

    github_list: List[Dict[str, Any]] = []
    for idx, entry in enumerate(sources.get("github") or []):
        if not isinstance(entry, dict):
            continue
        label = (
            entry.get("username")
            or (
                f"{entry.get('owner')}/{entry.get('repo')}"
                if entry.get("owner") and entry.get("repo")
                else f"trending:{entry.get('language') or 'all'}"
            )
        )
        github_list.append(
            {
                "index": idx,
                "label": label,
                "type": entry.get("type") or "",
                "enabled": bool(entry.get("enabled", True)),
            }
        )

    providers = [
        {
            "id": p.value,
            "default_model": AI_PROVIDER_DEFAULTS[p]["model"],
            "default_api_key_env": AI_PROVIDER_DEFAULTS[p]["api_key_env"],
            "default_base_url": AI_PROVIDER_DEFAULTS[p]["base_url"],
        }
        for p in AIProvider
    ]

    return {
        "ai": {
            "provider": ai.get("provider", "openai"),
            "model": ai.get("model", ""),
            "base_url": ai.get("base_url") or "",
            "api_key_env": ai.get("api_key_env", ""),
            "provider_chain": ai.get("provider_chain") or "",
            "languages": ai.get("languages") or ["zh"],
            "temperature": ai.get("temperature", 0.3),
            "max_tokens": ai.get("max_tokens", 4096),
        },
        "providers": providers,
        "network": {
            "proxy": network.get("proxy") or "",
        },
        "collection": {
            "time_window_hours": collection.get("time_window_hours", 24),
        },
        "digest": {
            "max_items": digest.get("max_items"),
            "group_by": digest.get("group_by", "category"),
        },
        "profile_settings": profile_settings,
        "sources": {
            "top_level": top_sources,
            "rss": rss_list,
            "github": github_list,
        },
        "secrets": get_masked_secrets(env_path),
    }


def apply_config_patch(
    config_path: Path,
    patch: Dict[str, Any],
) -> Config:
    """将 Web 配置中心提交的补丁合并进 data/config.json 并校验保存。"""
    raw = copy.deepcopy(load_raw_config(config_path))

    # 1. AI 配置
    if isinstance(patch.get("ai"), dict):
        ai_patch = patch["ai"]
        ai = raw.setdefault("ai", {})
        if "provider" in ai_patch and ai_patch["provider"]:
            ai["provider"] = str(ai_patch["provider"]).strip()
        if "model" in ai_patch and ai_patch["model"] is not None:
            ai["model"] = str(ai_patch["model"]).strip()
        if "base_url" in ai_patch:
            bu = str(ai_patch["base_url"] or "").strip()
            ai["base_url"] = bu or None
        if "api_key_env" in ai_patch and ai_patch["api_key_env"] is not None:
            ai["api_key_env"] = str(ai_patch["api_key_env"]).strip()
        if "provider_chain" in ai_patch:
            pc = str(ai_patch["provider_chain"] or "").strip()
            ai["provider_chain"] = pc or None
        if "languages" in ai_patch and isinstance(ai_patch["languages"], list):
            langs = [str(x).strip() for x in ai_patch["languages"] if str(x).strip()]
            if langs:
                ai["languages"] = langs

    # 2. 网络代理
    if isinstance(patch.get("network"), dict) and "proxy" in patch["network"]:
        proxy = str(patch["network"]["proxy"] or "").strip()
        if proxy:
            raw["network"] = {"proxy": proxy}
        else:
            raw["network"] = {"proxy": None}

    # 3. 抓取时间窗口
    if isinstance(patch.get("collection"), dict) and "time_window_hours" in patch["collection"]:
        hours = int(patch["collection"]["time_window_hours"])
        if hours <= 0 or hours > 720:
            raise ValueError("抓取时间窗口必须在 1 到 720 小时之间")
        raw.setdefault("collection", {})["time_window_hours"] = hours

    # 4. 摘要上限
    if isinstance(patch.get("digest"), dict) and "max_items" in patch["digest"]:
        val = patch["digest"]["max_items"]
        if val is None or str(val).strip() == "":
            raw.setdefault("digest", {})["max_items"] = None
        else:
            raw.setdefault("digest", {})["max_items"] = int(val)

    # 5. 各板块分数阈值
    if isinstance(patch.get("profile_settings"), dict):
        ps_target = raw.setdefault("processing", {}).setdefault("profile_settings", {})
        for pid, cfg in patch["profile_settings"].items():
            if not isinstance(cfg, dict):
                continue
            entry = dict(ps_target.get(pid) or {})
            if "threshold" in cfg:
                th = cfg["threshold"]
                if th is None or str(th).strip() == "":
                    entry["threshold"] = None
                else:
                    entry["threshold"] = float(th)
            if "topic_dedup" in cfg:
                entry["topic_dedup"] = bool(cfg["topic_dedup"])
            ps_target[pid] = entry

    # 6. 信息源启停开关
    if isinstance(patch.get("sources"), dict):
        src_patch = patch["sources"]
        sources = raw.setdefault("sources", {})

        if isinstance(src_patch.get("top_level"), dict):
            for field_name, enabled in src_patch["top_level"].items():
                if field_name in sources and isinstance(sources[field_name], dict):
                    sources[field_name]["enabled"] = bool(enabled)

        if isinstance(src_patch.get("rss"), dict):
            rss_list = sources.get("rss") or []
            for idx_str, enabled in src_patch["rss"].items():
                idx = int(idx_str)
                if 0 <= idx < len(rss_list) and isinstance(rss_list[idx], dict):
                    rss_list[idx]["enabled"] = bool(enabled)

        if isinstance(src_patch.get("github"), dict):
            gh_list = sources.get("github") or []
            for idx_str, enabled in src_patch["github"].items():
                idx = int(idx_str)
                if 0 <= idx < len(gh_list) and isinstance(gh_list[idx], dict):
                    gh_list[idx]["enabled"] = bool(enabled)

    return save_validated_config(config_path, raw)


def toggle_source_by_health_key(
    config_path: Path,
    health_key: str,
    enabled: bool,
) -> Tuple[bool, str]:
    """根据健康诊断中的 key（如 'Reddit' 或 'RSS Feeds/TechCrunch'）切换对应信息源开关。"""
    raw = copy.deepcopy(load_raw_config(config_path))
    sources = raw.get("sources") or {}

    if "/" in health_key:
        parent, sub = health_key.split("/", 1)
    else:
        parent, sub = health_key, None

    matched = False
    if sub is None and parent in TOP_LEVEL_SOURCE_MAP:
        field_name = TOP_LEVEL_SOURCE_MAP[parent]
        if isinstance(sources.get(field_name), dict):
            sources[field_name]["enabled"] = bool(enabled)
            matched = True
    elif parent == "RSS Feeds" and sub:
        for entry in sources.get("rss") or []:
            if isinstance(entry, dict) and (entry.get("name") == sub or entry.get("url") == sub):
                entry["enabled"] = bool(enabled)
                matched = True
    elif parent == "GitHub" and sub:
        for entry in sources.get("github") or []:
            if not isinstance(entry, dict):
                continue
            label = (
                entry.get("username")
                or (
                    f"{entry.get('owner')}/{entry.get('repo')}"
                    if entry.get("owner") and entry.get("repo")
                    else (
                        f"trending:{entry.get('language')}"
                        if entry.get("language")
                        else "trending"
                    )
                )
            )
            if label == sub:
                entry["enabled"] = bool(enabled)
                matched = True

    if not matched:
        return False, f"未在配置中找到可切换的信息源：{health_key}"

    save_validated_config(config_path, raw)
    action = "启用" if enabled else "禁用"
    return True, f"已{action}信息源：{health_key}"
