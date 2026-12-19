"""Web 控制台 Prompt 安全读写与备份恢复模块。

支持在线查看与修改：
1. ``profiles/dedup.md``（全局话题去重 Prompt）
2. ``profiles/<profile_id>/{match,analysis,enrichment}.md``（各板块分类/评分/富化 Prompt）
3. ``data/prompts/{weekly,monthly}.md``（周报/月报二次蒸馏自定义 Prompt）

安全与恢复：
- 严格白名单文件匹配，阻断任何路径穿越；
- 每次保存自动将旧版备份至 ``data/prompt_backups/``，支持一键恢复上一版本。
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from .._file_utils import _atomic_write_text
from ..periodic_digest import (
    DEFAULT_MONTHLY_SYSTEM_PROMPT_ZH,
    DEFAULT_WEEKLY_SYSTEM_PROMPT_ZH,
)


_PROFILE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_ALLOWED_PROFILE_PROMPTS = {
    "match.md": "分类匹配规则 (match.md)",
    "analysis.md": "评分与初筛标准 (analysis.md)",
    "enrichment.md": "深度总结与富化 (enrichment.md)",
}


def _resolve_profiles_dir(config_path: Path, project_root: Path) -> Path:
    profiles_rel = "profiles"
    if config_path.is_file():
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            rel = ((raw.get("processing") or {}).get("profiles_dir") or "profiles")
            profiles_rel = str(rel).strip() or "profiles"
        except Exception:
            pass
    p = Path(profiles_rel)
    return p if p.is_absolute() else (project_root / p)


def _backup_path(data_dir: Path, prompt_id: str) -> Path:
    safe_key = prompt_id.replace("/", "__")
    return data_dir / "prompt_backups" / f"{safe_key}.bak"


def _resolve_prompt_target(
    prompt_id: str,
    *,
    data_dir: Path,
    config_path: Path,
    project_root: Path,
) -> Tuple[Path, Optional[str]]:
    """校验 prompt_id 并返回 (物理文件路径, 内置默认内容或 None)。"""
    cleaned = (prompt_id or "").strip().replace("\\", "/")
    if not cleaned or ".." in cleaned or cleaned.startswith("/"):
        raise ValueError(f"无效的 Prompt 标识：{prompt_id}")

    profiles_dir = _resolve_profiles_dir(config_path, project_root).resolve()

    if cleaned == "profiles/dedup.md":
        target = (profiles_dir / "dedup.md").resolve()
        target.relative_to(profiles_dir)
        return target, None

    if cleaned == "periodic/weekly.md":
        return (data_dir / "prompts" / "weekly.md").resolve(), DEFAULT_WEEKLY_SYSTEM_PROMPT_ZH

    if cleaned == "periodic/monthly.md":
        return (data_dir / "prompts" / "monthly.md").resolve(), DEFAULT_MONTHLY_SYSTEM_PROMPT_ZH

    parts = cleaned.split("/")
    if len(parts) == 3 and parts[0] == "profiles":
        profile_id, fname = parts[1], parts[2]
        if not _PROFILE_ID_RE.fullmatch(profile_id) or fname not in _ALLOWED_PROFILE_PROMPTS:
            raise ValueError(f"不允许访问该 Prompt：{prompt_id}")
        target = (profiles_dir / profile_id / fname).resolve()
        target.relative_to(profiles_dir)
        return target, None

    raise ValueError(f"不支持的 Prompt 标识：{prompt_id}")


def list_prompts(
    *,
    data_dir: Path,
    config_path: Path,
    project_root: Path,
) -> List[Dict[str, Any]]:
    """列出所有可在线编辑的 Prompt 分组与元信息。"""
    profiles_dir = _resolve_profiles_dir(config_path, project_root)
    items: List[Dict[str, Any]] = []

    # 1. 全局与周期总结 Prompt
    dedup_path = profiles_dir / "dedup.md"
    if dedup_path.is_file():
        items.append(
            {
                "id": "profiles/dedup.md",
                "group": "全局与周期总结",
                "title": "全局话题去重 (dedup.md)",
                "has_backup": _backup_path(data_dir, "profiles/dedup.md").is_file(),
            }
        )

    for pid, title in (
        ("periodic/weekly.md", "周报二次蒸馏 (weekly.md)"),
        ("periodic/monthly.md", "月报二次蒸馏 (monthly.md)"),
    ):
        items.append(
            {
                "id": pid,
                "group": "全局与周期总结",
                "title": title,
                "has_backup": _backup_path(data_dir, pid).is_file(),
            }
        )

    # 2. 各板块 Profile Prompt
    if profiles_dir.is_dir():
        for child in sorted(profiles_dir.iterdir()):
            if not child.is_dir() or not _PROFILE_ID_RE.fullmatch(child.name):
                continue
            display = child.name
            meta_file = child / "profile.json"
            if meta_file.is_file():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    zh_name = (meta.get("display_names") or {}).get("zh") or meta.get("name")
                    if zh_name:
                        display = f"{zh_name} ({child.name})"
                except Exception:
                    pass

            for fname, label in _ALLOWED_PROFILE_PROMPTS.items():
                if (child / fname).is_file():
                    pid = f"profiles/{child.name}/{fname}"
                    items.append(
                        {
                            "id": pid,
                            "group": display,
                            "title": label,
                            "has_backup": _backup_path(data_dir, pid).is_file(),
                        }
                    )

    return items


def read_prompt(
    prompt_id: str,
    *,
    data_dir: Path,
    config_path: Path,
    project_root: Path,
) -> Dict[str, Any]:
    """读取指定 Prompt 的当前文本。"""
    target, default_text = _resolve_prompt_target(
        prompt_id,
        data_dir=data_dir,
        config_path=config_path,
        project_root=project_root,
    )
    if target.is_file():
        content = target.read_text(encoding="utf-8")
        is_custom = True
    elif default_text is not None:
        content = default_text
        is_custom = False
    else:
        raise FileNotFoundError(f"Prompt 文件不存在：{prompt_id}")

    return {
        "id": prompt_id,
        "content": content,
        "is_custom": is_custom,
        "has_default": default_text is not None,
        "has_backup": _backup_path(data_dir, prompt_id).is_file(),
    }


def save_prompt(
    prompt_id: str,
    content: str,
    *,
    data_dir: Path,
    config_path: Path,
    project_root: Path,
) -> Dict[str, Any]:
    """原子保存 Prompt 并在覆盖前自动备份上一版本。"""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Prompt 内容不能为空")
    if len(content) > 60000:
        raise ValueError("Prompt 内容过长（上限 60,000 字符）")

    target, _ = _resolve_prompt_target(
        prompt_id,
        data_dir=data_dir,
        config_path=config_path,
        project_root=project_root,
    )
    if target.is_file():
        bak = _backup_path(data_dir, prompt_id)
        bak.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(bak, target.read_text(encoding="utf-8"))

    target.parent.mkdir(parents=True, exist_ok=True)
    normalized = content.replace("\r\n", "\n").rstrip("\n") + "\n"
    _atomic_write_text(target, normalized)
    return read_prompt(
        prompt_id,
        data_dir=data_dir,
        config_path=config_path,
        project_root=project_root,
    )


def restore_prompt_backup(
    prompt_id: str,
    *,
    data_dir: Path,
    config_path: Path,
    project_root: Path,
) -> Dict[str, Any]:
    """恢复指定 Prompt 的最近一次备份（或周期 Prompt 的内置默认）。"""
    target, default_text = _resolve_prompt_target(
        prompt_id,
        data_dir=data_dir,
        config_path=config_path,
        project_root=project_root,
    )
    bak = _backup_path(data_dir, prompt_id)
    if bak.is_file():
        restored = bak.read_text(encoding="utf-8")
        target.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(target, restored)
    elif default_text is not None:
        if target.is_file():
            target.unlink()
    else:
        raise FileNotFoundError("未找到可恢复的备份版本")

    return read_prompt(
        prompt_id,
        data_dir=data_dir,
        config_path=config_path,
        project_root=project_root,
    )
