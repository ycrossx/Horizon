"""Web 控制台 Prompt 安全读写与备份恢复单测。"""

import json
from pathlib import Path

from starlette.testclient import TestClient

from src.web.auth import WebAuthManager
from src.web.server import create_app


def _setup_workspace(tmp_path: Path) -> TestClient:
    data_dir = tmp_path / "data"
    config_path = data_dir / "config.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    cfg = {
        "ai": {
            "provider": "openai",
            "model": "gpt-4o-mini",
            "api_key_env": "OPENAI_API_KEY",
            "languages": ["zh"],
        },
        "sources": {"hackernews": {"enabled": True}},
        "processing": {"profiles_dir": "profiles"},
    }
    config_path.write_text(json.dumps(cfg), encoding="utf-8")

    profiles_dir = tmp_path / "profiles"
    (profiles_dir / "tech-news").mkdir(parents=True, exist_ok=True)
    (profiles_dir / "dedup.md").write_text("# Dedup V1\n", encoding="utf-8")
    (profiles_dir / "tech-news" / "profile.json").write_text(
        json.dumps({"id": "tech-news", "display_names": {"zh": "科技新闻"}}),
        encoding="utf-8",
    )
    (profiles_dir / "tech-news" / "analysis.md").write_text("# Analysis V1\n", encoding="utf-8")

    app = create_app(
        data_dir=data_dir,
        config_path=config_path,
        env_path=tmp_path / ".env",
        project_root=tmp_path,
        auth_manager=WebAuthManager("pwd-prompt"),
    )
    client = TestClient(app)
    client.post("/api/auth/login", json={"password": "pwd-prompt"})
    return client


def test_prompts_list_read_save_backup_and_restore(tmp_path: Path) -> None:
    client = _setup_workspace(tmp_path)

    # 1. 列出 Prompt
    listing = client.get("/api/prompts").json()["items"]
    ids = {it["id"] for it in listing}
    assert "profiles/dedup.md" in ids
    assert "profiles/tech-news/analysis.md" in ids
    assert "periodic/weekly.md" in ids
    assert "periodic/monthly.md" in ids

    # 2. 读取与保存板块 Prompt，验证自动备份与恢复
    r1 = client.get("/api/prompts/item", params={"id": "profiles/tech-news/analysis.md"}).json()
    assert r1["content"].strip() == "# Analysis V1"

    s1 = client.post(
        "/api/prompts/save",
        json={"id": "profiles/tech-news/analysis.md", "content": "# Analysis V2\n更严格评分"},
    )
    assert s1.status_code == 200
    assert s1.json()["data"]["has_backup"] is True
    assert "更严格评分" in (tmp_path / "profiles/tech-news/analysis.md").read_text(encoding="utf-8")

    res = client.post("/api/prompts/restore", json={"id": "profiles/tech-news/analysis.md"})
    assert res.status_code == 200
    assert res.json()["data"]["content"].strip() == "# Analysis V1"

    # 3. 周期 Prompt 未自定义时展示内置默认，保存后落盘到 data/prompts/weekly.md
    rw = client.get("/api/prompts/item", params={"id": "periodic/weekly.md"}).json()
    assert rw["is_custom"] is False
    assert "周报" in rw["content"]

    sw = client.post(
        "/api/prompts/save",
        json={"id": "periodic/weekly.md", "content": "自定义周报规则 {period_id}"},
    )
    assert sw.status_code == 200
    assert (tmp_path / "data/prompts/weekly.md").is_file()

    # 4. 路径穿越与非法文件名必须被拒绝
    assert client.get("/api/prompts/item", params={"id": "../.env"}).status_code == 400
    assert client.get("/api/prompts/item", params={"id": "profiles/tech-news/profile.json"}).status_code == 400
    assert (
        client.post("/api/prompts/save", json={"id": "profiles/dedup.md", "content": "   "}).status_code
        == 400
    )
