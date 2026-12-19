"""周报与月报二次蒸馏引擎及 Web 整周期打包单测。"""

import asyncio
from datetime import date
import io
import json
from pathlib import Path
import zipfile

import pytest
from starlette.testclient import TestClient

from src.ai.client import AIClient
from src.periodic_digest import (
    collect_period_sources,
    generate_periodic_digest,
    list_periodic_reports,
    resolve_period_id,
)
from src.web.auth import WebAuthManager
from src.web.server import create_app


class _DummyAIClient(AIClient):
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    async def complete(
        self,
        system: str,
        user: str,
        temperature=None,
        max_tokens=None,
    ) -> str:
        self.calls.append((system, user))
        return self.reply


def _write_config(config_path: Path) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    cfg = {
        "ai": {
            "provider": "openai",
            "model": "gpt-4o-mini",
            "api_key_env": "OPENAI_API_KEY",
            "languages": ["zh"],
        },
        "sources": {"hackernews": {"enabled": True}},
    }
    config_path.write_text(json.dumps(cfg), encoding="utf-8")


def test_resolve_period_id() -> None:
    pid_w, start_w, end_w = resolve_period_id("weekly", date(2026, 12, 19))
    assert pid_w == "2026-W51"
    assert start_w == date(2026, 12, 14)
    assert end_w == date(2026, 12, 20)

    pid_m, start_m, end_m = resolve_period_id("monthly", date(2026, 12, 19))
    assert pid_m == "2026-12"
    assert start_m == date(2026, 12, 1)
    assert end_m == date(2026, 12, 31)


def test_generate_weekly_then_monthly_prefers_weekly(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    summaries_dir = data_dir / "summaries"
    summaries_dir.mkdir(parents=True, exist_ok=True)
    _write_config(data_dir / "config.json")

    (summaries_dir / "horizon-2026-12-17-zh.md").write_text("# Day 17\nEvent A starts.", encoding="utf-8")
    (summaries_dir / "horizon-2026-12-19-zh.md").write_text("# Day 19\nEvent A concludes.", encoding="utf-8")

    ai_w = _DummyAIClient("# Horizon 周报：2026-W51\n\n## 本周核心主线\n- Event A 完整脉络")
    res_w = asyncio.run(
        generate_periodic_digest(
            data_dir,
            "weekly",
            ref_date=date(2026, 12, 19),
            ai_client=ai_w,
        )
    )
    assert res_w["period_id"] == "2026-W51"
    assert res_w["source_kind"] == "daily"
    assert res_w["source_count"] == 2
    assert (summaries_dir / "weekly-2026-W51-zh.md").is_file()
    assert (data_dir / "archive" / "weekly-2026-W51-zh.html").is_file()

    # 月报应优先读取刚生成的周报，而非重复读取原始日报
    collected_m = collect_period_sources(summaries_dir, "monthly", ref_date=date(2026, 12, 19), language="zh")
    assert collected_m["source_kind"] == "weekly"
    assert [p.name for p in collected_m["files"]] == ["weekly-2026-W51-zh.md"]

    ai_m = _DummyAIClient("# Horizon 月报：2026-12\n\n## 本月格局演变\n- 主线总结")
    res_m = asyncio.run(
        generate_periodic_digest(
            data_dir,
            "monthly",
            ref_date=date(2026, 12, 19),
            ai_client=ai_m,
        )
    )
    assert res_m["period_id"] == "2026-12"
    assert res_m["source_kind"] == "weekly"
    assert len(list_periodic_reports(data_dir)) == 2


def test_period_zip_includes_periodic_and_daily_docs(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    summaries_dir = data_dir / "summaries"
    archive_dir = data_dir / "archive"
    summaries_dir.mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)
    _write_config(data_dir / "config.json")

    (summaries_dir / "horizon-2026-12-18-zh.md").write_text("# Day 18", encoding="utf-8")
    (summaries_dir / "weekly-2026-W51-zh.md").write_text("# Weekly 51", encoding="utf-8")
    (archive_dir / "weekly-2026-W51-zh.html").write_text("<html>Weekly 51</html>", encoding="utf-8")

    app = create_app(
        data_dir=data_dir,
        config_path=data_dir / "config.json",
        env_path=tmp_path / ".env",
        project_root=tmp_path,
        auth_manager=WebAuthManager("pwd-123"),
    )
    client = TestClient(app)
    client.post("/api/auth/login", json={"password": "pwd-123"})

    archives = client.get("/api/archives").json()
    assert len(archives["periodic"]) == 1
    assert archives["periodic"][0]["period_key"] == "weekly-2026-W51"
    # 周报文件不应混入每日 issues 列表
    assert all("weekly-" not in f for iss in archives["issues"] for f in iss["md_files"])

    zip_resp = client.get("/api/download/period-zip/weekly-2026-W51")
    assert zip_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
        names = set(zf.namelist())
        assert "periodic/weekly-2026-W51-zh.md" in names
        assert "periodic/weekly-2026-W51-zh.html" in names
        assert "daily/horizon-2026-12-18-zh.md" in names


def test_empty_period_raises_clear_error(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_config(data_dir / "config.json")
    with pytest.raises(ValueError, match="未找到"):
        asyncio.run(
            generate_periodic_digest(
                data_dir,
                "weekly",
                ref_date=date(2026, 12, 19),
                ai_client=_DummyAIClient("unused"),
            )
        )
