from datetime import datetime, timezone
from pathlib import Path

from src.agent_export import write_agent_prompt_pack
from src.ai.prompting.deduplication import TOPIC_DEDUP_SYSTEM, load_topic_dedup_system
from src.models import Config, ContentItem, SourceType
from src.processing import ProfileRegistry, pre_classify_items


def test_load_topic_dedup_system_reads_custom_file_and_falls_back(tmp_path: Path):
    # 缺失时回退内置默认
    assert load_topic_dedup_system(tmp_path) == TOPIC_DEDUP_SYSTEM

    # 空白文件时回退内置默认
    dedup_file = tmp_path / "dedup.md"
    dedup_file.write_text("   \n  ", encoding="utf-8")
    assert load_topic_dedup_system(tmp_path) == TOPIC_DEDUP_SYSTEM

    # 存在有效内容时优先加载自定义文件
    dedup_file.write_text("Custom dedup rule for testing.", encoding="utf-8")
    assert load_topic_dedup_system(tmp_path) == "Custom dedup rule for testing."


def test_repo_profiles_dedup_md_is_loaded():
    loaded = load_topic_dedup_system("profiles")
    assert "congressional hearing" in loaded


def test_write_agent_prompt_pack_includes_rules_and_grouped_items(tmp_path: Path):
    config = Config.model_validate(
        {
            "ai": {
                "provider": "deepseek",
                "model": "deepseek-chat",
                "api_key_env": "DEEPSEEK_API_KEY",
            },
            "sources": {},
        }
    )
    profiles = ProfileRegistry.load(Path("profiles"), config.processing.default_profile)
    items = [
        ContentItem(
            id="rss:cnbc:1",
            source_type=SourceType.RSS,
            title="Fed holds interest rates steady",
            url="https://example.com/fed",
            content="The Federal Reserve kept benchmark rates unchanged.",
            published_at=datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc),
            profile="finance-news",
            metadata={"source_name": "CNBC Finance"},
        ),
        ContentItem(
            id="hn:story:1",
            source_type=SourceType.HACKERNEWS,
            title="New open source LLM runtime released",
            url="https://example.com/llm",
            content="A fast C++ runtime for local inference.",
            published_at=datetime(2026, 12, 14, 11, 0, tzinfo=timezone.utc),
            profile="tech-news",
            metadata={"source_name": "Hacker News"},
        ),
    ]
    pre_classify_items(items, profiles)

    pack_path = write_agent_prompt_pack(
        items,
        config,
        profiles,
        tmp_path / "agent-prompt.md",
        date_str="2026-12-14",
        language="zh",
        html_report_name="items-20261214.html",
    )

    text = pack_path.read_text(encoding="utf-8")
    assert "data/summaries/horizon-2026-12-14-zh.md" in text
    assert "python -m src.archive_html" in text
    assert "items-20261214.html" in text
    assert "Fed holds interest rates steady" in text
    assert "New open source LLM runtime released" in text
    assert "profiles/dedup.md" in text
