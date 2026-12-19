"""Horizon 家庭服务器 Web 控制台服务端、鉴权与安全配置中心单测。"""

import io
import json
from pathlib import Path
import zipfile

import pytest
from starlette.testclient import TestClient

from src.health import record_fetch_report
from src.orchestrator import FetchReport, SourceFetchOutcome
from src.web.auth import WebAuthManager, WebAuthNotConfiguredError
from src.web.config_api import mask_secret, update_env_secrets
from src.web.server import create_app


def _write_minimal_config(config_path: Path) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    cfg = {
        "ai": {
            "provider": "openai",
            "model": "gpt-4o-mini",
            "api_key_env": "OPENAI_API_KEY",
            "languages": ["zh"],
        },
        "sources": {
            "hackernews": {"enabled": True},
            "reddit": {"enabled": True},
            "rss": [
                {
                    "name": "BrokenFeed",
                    "url": "https://example.com/feed.xml",
                    "enabled": True,
                }
            ],
        },
        "network": {"proxy": None},
        "collection": {"time_window_hours": 24},
        "digest": {"max_items": None},
        "processing": {
            "profile_settings": {
                "tech-news": {"threshold": 8.0, "topic_dedup": True},
                "tech-blog": {"threshold": 6.0, "topic_dedup": True},
            }
        },
    }
    config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def _make_client(tmp_path: Path, password: str = "super-secret-123") -> TestClient:
    data_dir = tmp_path / "data"
    config_path = data_dir / "config.json"
    env_path = tmp_path / ".env"
    _write_minimal_config(config_path)
    env_path.write_text(
        "OPENAI_API_KEY=sk-proj-1234567890abcdef\nHORIZON_WEB_PASSWORD=super-secret-123\n",
        encoding="utf-8",
    )
    app = create_app(
        data_dir=data_dir,
        config_path=config_path,
        env_path=env_path,
        project_root=tmp_path,
        auth_manager=WebAuthManager(password=password),
    )
    return TestClient(app)


def test_refuse_startup_without_password(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HORIZON_WEB_PASSWORD", raising=False)
    with pytest.raises(WebAuthNotConfiguredError):
        create_app(data_dir=tmp_path / "data", env_path=tmp_path / ".env")


def test_auth_protection_login_logout_and_rate_limit(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # 未登录时页面重定向、API 返回 401
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == "/login"
    assert client.get("/api/archives").status_code == 401
    assert client.get("/healthz").status_code == 200

    # 连续错 5 次触发限流
    for _ in range(5):
        r = client.post("/api/auth/login", json={"password": "wrong"})
        assert r.status_code == 401
    r_limited = client.post("/api/auth/login", json={"password": "super-secret-123"})
    assert r_limited.status_code == 429

    # 新建客户端测试正常登录与登出
    client2 = _make_client(tmp_path)
    r_ok = client2.post("/api/auth/login", json={"password": "super-secret-123"})
    assert r_ok.status_code == 200
    assert "httponly" in r_ok.headers.get("set-cookie", "").lower()
    assert client2.get("/").status_code == 200
    assert client2.get("/api/auth/status").json()["authenticated"] is True

    client2.post("/api/auth/logout")
    assert client2.get("/api/archives").status_code == 401


def test_archives_browse_download_zip_and_traversal_block(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    client.post("/api/auth/login", json={"password": "super-secret-123"})

    archive_dir = tmp_path / "data" / "archive"
    summaries_dir = tmp_path / "data" / "summaries"
    archive_dir.mkdir(parents=True, exist_ok=True)
    summaries_dir.mkdir(parents=True, exist_ok=True)

    (archive_dir / "index.html").write_text("<html>index</html>", encoding="utf-8")
    (archive_dir / "horizon-2026-12-19-zh.html").write_text("<html>daily</html>", encoding="utf-8")
    (archive_dir / "raw-2026-12-19.html").write_text("<html>raw</html>", encoding="utf-8")
    (summaries_dir / "horizon-2026-12-19-zh.md").write_text("# Daily\nHello", encoding="utf-8")

    listing = client.get("/api/archives").json()
    assert listing["has_index"] is True
    assert len(listing["issues"]) == 1
    assert listing["issues"][0]["date"] == "2026-12-19"
    assert listing["issues"][0]["raw_html"] == "raw-2026-12-19.html"

    # 在线浏览与单文件下载
    assert client.get("/archive/horizon-2026-12-19-zh.html").text == "<html>daily</html>"
    md_preview = client.get("/preview/md/horizon-2026-12-19-zh.md")
    assert md_preview.status_code == 200
    assert "Hello" in md_preview.text
    assert client.get("/preview/md/../config.json").status_code == 404
    dl = client.get("/api/download/file", params={"kind": "summary", "name": "horizon-2026-12-19-zh.md"})
    assert dl.status_code == 200
    assert "# Daily" in dl.text

    # 路径穿越防护
    assert client.get("/api/download/file", params={"kind": "summary", "name": "../config.json"}).status_code == 404

    # 整期 ZIP 打包下载
    zip_resp = client.get("/api/download/zip/2026-12-19")
    assert zip_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
        names = set(zf.namelist())
        assert "archive/horizon-2026-12-19-zh.html" in names
        assert "archive/raw-2026-12-19.html" in names
        assert "summaries/horizon-2026-12-19-zh.md" in names


def test_config_center_and_secret_isolation(tmp_path: Path) -> None:
    assert mask_secret("sk-proj-1234567890abcdef") == "sk-p****cdef"
    assert mask_secret("short") == "****"

    client = _make_client(tmp_path)
    client.post("/api/auth/login", json={"password": "super-secret-123"})

    # 读取配置：API Key 必须脱敏
    view = client.get("/api/config").json()
    openai_sec = next(s for s in view["secrets"] if s["key"] == "OPENAI_API_KEY")
    assert openai_sec["configured"] is True
    assert openai_sec["masked"] == "sk-p****cdef"
    assert "1234567890" not in json.dumps(view)

    # 提交掩码不应覆盖真实密钥；提交新值应更新 .env 且绝不写入 config.json
    save_resp = client.post(
        "/api/config",
        json={
            "config": {
                "network": {"proxy": "http://127.0.0.1:7890"},
                "collection": {"time_window_hours": 48},
                "profile_settings": {
                    "tech-news": {"threshold": 7.5, "topic_dedup": True}
                },
            },
            "trackers": {
                "github": {"top_n": 25, "since": "weekly"},
                "starter_story": {"top_n": 12},
            },
            "secrets": {
                "OPENAI_API_KEY": "sk-p****cdef",  # 掩码应被忽略
                "DEEPSEEK_API_KEY": "sk-deepseek-new-secret-9999",
            },
        },
    )
    assert save_resp.status_code == 200

    saved_cfg = json.loads((tmp_path / "data" / "config.json").read_text(encoding="utf-8"))
    assert saved_cfg["network"]["proxy"] == "http://127.0.0.1:7890"
    assert saved_cfg["collection"]["time_window_hours"] == 48
    assert saved_cfg["processing"]["profile_settings"]["tech-news"]["threshold"] == 7.5
    assert "sk-deepseek" not in json.dumps(saved_cfg)

    env_text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "OPENAI_API_KEY=sk-proj-1234567890abcdef" in env_text
    assert "DEEPSEEK_API_KEY=sk-deepseek-new-secret-9999" in env_text

    # 非法阈值应被 Pydantic 拦截并返回 400
    bad = client.post(
        "/api/config",
        json={"config": {"profile_settings": {"tech-news": {"threshold": 99.0}}}},
    )
    assert bad.status_code == 400


def test_health_dashboard_and_one_click_disable_source(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    client.post("/api/auth/login", json={"password": "super-secret-123"})

    report = FetchReport(
        outcomes=[
            SourceFetchOutcome(
                source_name="RSS Feeds",
                status="partial_failure",
                failures={"BrokenFeed": "404 Not Found"},
            ),
            SourceFetchOutcome(source_name="Reddit", status="failure", error="429"),
        ]
    )
    record_fetch_report(tmp_path / "data", report)

    health = client.get("/api/health").json()
    assert health["total_runs"] == 1
    assert len(health["consecutive_failures"]) >= 2

    # 一键禁用 RSS 子源和顶层 Reddit
    r1 = client.post("/api/health/toggle-source", json={"key": "RSS Feeds/BrokenFeed", "enabled": False})
    assert r1.status_code == 200
    r2 = client.post("/api/health/toggle-source", json={"key": "Reddit", "enabled": False})
    assert r2.status_code == 200

    saved_cfg = json.loads((tmp_path / "data" / "config.json").read_text(encoding="utf-8"))
    assert saved_cfg["sources"]["rss"][0]["enabled"] is False
    assert saved_cfg["sources"]["reddit"]["enabled"] is False


def test_env_newline_injection_rejected(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    with pytest.raises(ValueError):
        update_env_secrets(env_path, {"OPENAI_API_KEY": "bad\nHORIZON_WEB_PASSWORD=hacked"})


def test_daily_scan_status_and_trigger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeProc:
        pid = 43210

        async def wait(self) -> int:
            return 0

    async def _fake_exec(*_args, **kwargs):
        stdout = kwargs.get("stdout")
        if stdout is not None:
            stdout.write("Horizon mock daily scan ok\n")
            stdout.flush()
        return _FakeProc()

    monkeypatch.setattr("asyncio.create_subprocess_exec", _fake_exec)

    client = _make_client(tmp_path)
    client.post("/api/auth/login", json={"password": "super-secret-123"})

    st0 = client.get("/api/scan/daily/status").json()
    assert st0["status"] == "idle"

    trig = client.post("/api/scan/daily")
    assert trig.status_code == 202

    st1 = client.get("/api/scan/daily/status").json()
    assert st1["status"] in {"running", "success"}
    if st1["status"] == "success":
        assert "Horizon mock daily scan ok" in st1["log_tail"]
