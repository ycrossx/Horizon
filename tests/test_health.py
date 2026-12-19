"""信息源健康记录与失效诊断模块单测。"""

from pathlib import Path

from src.health import (
    get_health_path,
    load_health_records,
    record_fetch_report,
    record_tracker_health,
    summarize_health,
)
from src.orchestrator import FetchReport, SourceFetchOutcome


def test_record_and_summarize_consecutive_failures(tmp_path: Path) -> None:
    report1 = FetchReport(
        outcomes=[
            SourceFetchOutcome(source_name="Hacker News", status="success", items=[]),
            SourceFetchOutcome(
                source_name="RSS Feeds",
                status="partial_failure",
                items=[],
                failures={"BrokenFeed": "TimeoutError: timed out"},
            ),
            SourceFetchOutcome(
                source_name="Reddit",
                status="failure",
                error="HTTPStatusError: 429",
            ),
        ]
    )
    record_fetch_report(tmp_path, report1, recorded_at="2026-12-18T08:00:00+00:00")

    report2 = FetchReport(
        outcomes=[
            SourceFetchOutcome(source_name="Hacker News", status="success", items=[]),
            SourceFetchOutcome(
                source_name="RSS Feeds",
                status="partial_failure",
                items=[],
                failures={"BrokenFeed": "TimeoutError: timed out again"},
            ),
            SourceFetchOutcome(source_name="Reddit", status="success", items=[]),
        ]
    )
    record_fetch_report(tmp_path, report2, recorded_at="2026-12-19T08:00:00+00:00")

    summary = summarize_health(tmp_path)
    assert summary["total_runs"] == 2
    assert summary["latest_run"]["run_status"] == "partial_failure"
    assert summary["latest_run"]["issue_count"] == 2  # RSS Feeds + RSS Feeds/BrokenFeed

    by_key = {row["key"]: row for row in summary["consecutive_failures"]}
    assert by_key["RSS Feeds/BrokenFeed"]["consecutive_failures"] == 2
    assert by_key["RSS Feeds/BrokenFeed"]["total_failures"] == 2
    assert by_key["RSS Feeds"]["consecutive_failures"] == 2
    # Reddit 第 2 次已恢复，连续失败清零，但保留历史 total_failures=1
    assert by_key["Reddit"]["consecutive_failures"] == 0
    assert by_key["Reddit"]["total_failures"] == 1
    assert by_key["Reddit"]["last_success_at"] == "2026-12-19T08:00:00+00:00"


def test_sub_source_recovery_resets_consecutive_count(tmp_path: Path) -> None:
    report1 = FetchReport(
        outcomes=[
            SourceFetchOutcome(
                source_name="RSS Feeds",
                status="partial_failure",
                failures={"FlakyBlog": "502 Bad Gateway"},
            )
        ]
    )
    report2 = FetchReport(
        outcomes=[
            SourceFetchOutcome(source_name="RSS Feeds", status="success"),
        ]
    )
    record_fetch_report(tmp_path, report1, recorded_at="2026-12-18T08:00:00+00:00")
    record_fetch_report(tmp_path, report2, recorded_at="2026-12-19T08:00:00+00:00")

    summary = summarize_health(tmp_path)
    by_key = {row["key"]: row for row in summary["consecutive_failures"]}
    assert by_key["RSS Feeds/FlakyBlog"]["consecutive_failures"] == 0
    assert by_key["RSS Feeds/FlakyBlog"]["last_status"] == "success"
    assert by_key["RSS Feeds/FlakyBlog"]["total_failures"] == 1


def test_corrupted_jsonl_lines_are_skipped(tmp_path: Path) -> None:
    health_path = get_health_path(tmp_path)
    health_path.parent.mkdir(parents=True, exist_ok=True)
    health_path.write_text("not-json\n{}\n", encoding="utf-8")

    record_tracker_health(
        tmp_path,
        "GitHub Top N",
        "failure",
        error="503 Service Unavailable",
        recorded_at="2026-12-19T09:00:00+00:00",
    )
    records = load_health_records(tmp_path)
    assert len(records) == 1
    assert records[0]["run_kind"] == "tracker"
    summary = summarize_health(tmp_path)
    assert summary["consecutive_failures"][0]["key"] == "GitHub Top N"
    assert summary["consecutive_failures"][0]["consecutive_failures"] == 1
