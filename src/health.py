"""信息源抓取健康记录与失效诊断模块。

将每次抓取的 FetchReport 或独立追踪器的运行结果持久化到
``data/health/fetch-health.jsonl``，并提供最近一次异常摘要与
历史连续失败排行，供 Web 控制台诊断与一键禁用失效源。
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


HEALTH_DIR_NAME = "health"
HEALTH_FILENAME = "fetch-health.jsonl"
DEFAULT_MAX_HISTORY = 500


def get_health_path(data_dir: Path) -> Path:
    """返回健康日志文件路径。"""
    return Path(data_dir) / HEALTH_DIR_NAME / HEALTH_FILENAME


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_entries_from_report(report: Any) -> List[Dict[str, Any]]:
    """从 FetchReport（鸭子类型）中提取扁平化的源与子源健康条目。"""
    entries: List[Dict[str, Any]] = []
    outcomes = getattr(report, "outcomes", None) or []
    for outcome in outcomes:
        source_name = str(getattr(outcome, "source_name", "unknown"))
        status = str(getattr(outcome, "status", "unknown"))
        items = getattr(outcome, "items", None) or []
        error = getattr(outcome, "error", None)
        failures: Dict[str, str] = dict(getattr(outcome, "failures", None) or {})

        entries.append(
            {
                "key": source_name,
                "source": source_name,
                "sub_source": None,
                "status": status,
                "item_count": len(items),
                "error": str(error) if error else None,
            }
        )

        # 展开子源级别的失败（如 RSS Feeds 下的单个 Feed、Reddit 下的单个版块）
        for sub_name, sub_error in failures.items():
            sub_key = f"{source_name}/{sub_name}"
            entries.append(
                {
                    "key": sub_key,
                    "source": source_name,
                    "sub_source": str(sub_name),
                    "status": "failure",
                    "item_count": 0,
                    "error": str(sub_error),
                }
            )
    return entries


def _append_health_record(
    data_dir: Path,
    record: Dict[str, Any],
    *,
    max_history: int = DEFAULT_MAX_HISTORY,
) -> Path:
    """追加一条健康记录并在超出上限时裁剪旧记录。"""
    health_path = get_health_path(data_dir)
    health_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False)
    with health_path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")

    # 超过上限时仅保留最近 max_history 条，防止长期运行文件无限增长
    if max_history > 0:
        try:
            lines = health_path.read_text(encoding="utf-8").splitlines()
            if len(lines) > max_history:
                trimmed = "\n".join(lines[-max_history:]) + "\n"
                health_path.write_text(trimmed, encoding="utf-8")
        except OSError:
            pass
    return health_path


def record_fetch_report(
    data_dir: Path,
    report: Any,
    *,
    recorded_at: Optional[str] = None,
    run_kind: str = "daily_fetch",
) -> Path:
    """将一次 FetchReport 持久化到 fetch-health.jsonl。"""
    entries = _extract_entries_from_report(report)
    run_status = str(getattr(report, "status", "unknown"))
    record = {
        "recorded_at": recorded_at or _utc_now_iso(),
        "run_kind": run_kind,
        "run_status": run_status,
        "entries": entries,
    }
    return _append_health_record(data_dir, record)


def record_tracker_health(
    data_dir: Path,
    tracker_name: str,
    status: str,
    item_count: int = 0,
    *,
    error: Optional[str] = None,
    failures: Optional[Dict[str, str]] = None,
    recorded_at: Optional[str] = None,
) -> Path:
    """记录独立追踪器（如 GitHub Top N / Starter Story Top N）的抓取健康状态。"""
    entries: List[Dict[str, Any]] = [
        {
            "key": tracker_name,
            "source": tracker_name,
            "sub_source": None,
            "status": status,
            "item_count": item_count,
            "error": error,
        }
    ]
    for sub_name, sub_err in (failures or {}).items():
        entries.append(
            {
                "key": f"{tracker_name}/{sub_name}",
                "source": tracker_name,
                "sub_source": str(sub_name),
                "status": "failure",
                "item_count": 0,
                "error": str(sub_err),
            }
        )
    record = {
        "recorded_at": recorded_at or _utc_now_iso(),
        "run_kind": "tracker",
        "run_status": status,
        "entries": entries,
    }
    return _append_health_record(data_dir, record)


def load_health_records(
    data_dir: Path,
    *,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """按时间正序读取健康记录，自动跳过损坏行。"""
    health_path = get_health_path(data_dir)
    if not health_path.exists():
        return []

    records: List[Dict[str, Any]] = []
    try:
        raw_lines = health_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []

    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and isinstance(parsed.get("entries"), list):
            records.append(parsed)

    if limit is not None and limit > 0:
        return records[-limit:]
    return records


def _is_unhealthy_status(status: str) -> bool:
    return status in {"failure", "partial_failure", "empty"}


def _is_hard_failure(status: str) -> bool:
    return status in {"failure", "partial_failure"}


def summarize_health(
    data_dir: Path,
    *,
    limit: int = 200,
) -> Dict[str, Any]:
    """汇总信息源健康诊断数据：最近一次扫描 + 历史连续失败排行。"""
    records = load_health_records(data_dir, limit=limit)
    if not records:
        return {
            "total_runs": 0,
            "latest_run": None,
            "consecutive_failures": [],
            "recent_runs": [],
        }

    # 按时间正序累积各源的连续失败次数
    stats: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        ts = str(rec.get("recorded_at") or "")
        entries: Iterable[Dict[str, Any]] = rec.get("entries") or []
        seen_sub_failures: set[str] = set()
        seen_parents: set[str] = set()

        for entry in entries:
            key = str(entry.get("key") or entry.get("source") or "unknown")
            source = str(entry.get("source") or key)
            sub_source = entry.get("sub_source")
            status = str(entry.get("status") or "unknown")
            error = entry.get("error")

            if sub_source:
                seen_sub_failures.add(key)
            else:
                seen_parents.add(source)

            st = stats.setdefault(
                key,
                {
                    "key": key,
                    "source": source,
                    "sub_source": sub_source,
                    "consecutive_failures": 0,
                    "total_failures": 0,
                    "total_runs": 0,
                    "last_status": status,
                    "last_error": error,
                    "last_seen_at": ts,
                    "last_success_at": None,
                },
            )
            st["total_runs"] += 1
            st["last_status"] = status
            st["last_seen_at"] = ts
            if _is_hard_failure(status):
                st["consecutive_failures"] += 1
                st["total_failures"] += 1
                if error:
                    st["last_error"] = str(error)
            elif status == "empty":
                # 空结果不计为硬失败，但保留状态供排查；不重置硬失败还是视为恢复？
                # 空结果说明请求成功到达，只是时间窗口内无新内容，重置连续硬失败
                st["consecutive_failures"] = 0
                st["last_error"] = None
            elif status == "success":
                st["consecutive_failures"] = 0
                st["last_error"] = None
                st["last_success_at"] = ts

        # 若某父源本次运行存在且未再报告某子源失败，说明该子源本次恢复正常，清零其连续失败
        for key, st in stats.items():
            if (
                st["sub_source"] is not None
                and st["source"] in seen_parents
                and key not in seen_sub_failures
                and st["consecutive_failures"] > 0
            ):
                st["consecutive_failures"] = 0
                st["last_status"] = "success"
                st["last_error"] = None
                st["last_success_at"] = ts

    # 最近一次 daily_fetch（若没有则取最后一条）
    daily_records = [r for r in records if r.get("run_kind") != "tracker"]
    latest = daily_records[-1] if daily_records else records[-1]
    latest_entries = latest.get("entries") or []
    latest_issues = [
        e for e in latest_entries if _is_unhealthy_status(str(e.get("status") or ""))
    ]

    latest_summary = {
        "recorded_at": latest.get("recorded_at"),
        "run_kind": latest.get("run_kind", "daily_fetch"),
        "run_status": latest.get("run_status", "unknown"),
        "total_checked": len([e for e in latest_entries if not e.get("sub_source")]),
        "issue_count": len(latest_issues),
        "issues": latest_issues,
        "entries": latest_entries,
    }

    # 连续失败排行：优先展示当前仍处于连续失败的源，其次历史总失败次数高的源
    failing_list = [
        st for st in stats.values() if st["consecutive_failures"] > 0 or st["total_failures"] > 0
    ]
    failing_list.sort(
        key=lambda item: (
            -item["consecutive_failures"],
            -item["total_failures"],
            item["key"],
        )
    )

    recent_runs = [
        {
            "recorded_at": r.get("recorded_at"),
            "run_kind": r.get("run_kind", "daily_fetch"),
            "run_status": r.get("run_status", "unknown"),
            "issue_count": sum(
                1
                for e in (r.get("entries") or [])
                if _is_hard_failure(str(e.get("status") or ""))
            ),
        }
        for r in reversed(records[-15:])
    ]

    return {
        "total_runs": len(records),
        "latest_run": latest_summary,
        "consecutive_failures": failing_list,
        "recent_runs": recent_runs,
    }
