from datetime import datetime, timezone

from src.ai.enricher import _strip_inline_tool_refs
from src.models import ContentItem, SourceType
from src.processing import sanitize_items_html, strip_html_tags


def test_strip_html_tags_removes_markup_and_decodes_entities():
    raw = '<div align="right"><p>Hello <strong>World</strong> &amp; AI!</p><script>alert(1)</script><ul><li>Item 1</li><li>Item 2</li></ul></div>'
    cleaned = strip_html_tags(raw)
    assert "<" not in cleaned and ">" not in cleaned
    assert "alert(1)" not in cleaned
    assert "Hello World & AI!" in cleaned
    assert "Item 1" in cleaned
    assert "Item 2" in cleaned


def test_strip_html_tags_preserves_plain_text_comparisons():
    text = "Latency dropped when batch_size < 32 and throughput > 100."
    assert strip_html_tags(text) == text


def test_sanitize_items_html_cleans_title_and_content_in_place():
    items = [
        ContentItem(
            id="rss:test:1",
            source_type=SourceType.RSS,
            title="<b>Breaking</b>: Market &amp; Tech",
            url="https://example.com/1",
            content="<p>First paragraph.</p><p>Second <a href='https://x.com'>link</a>.</p>",
            published_at=datetime.now(timezone.utc),
        ),
        ContentItem(
            id="rss:test:2",
            source_type=SourceType.RSS,
            title="Plain title",
            url="https://example.com/2",
            content="Plain content without tags",
            published_at=datetime.now(timezone.utc),
        ),
    ]

    cleaned_count = sanitize_items_html(items)

    assert cleaned_count == 1
    assert items[0].title == "Breaking: Market & Tech"
    assert items[0].content == "First paragraph.\n\nSecond link."
    assert items[1].title == "Plain title"
    assert items[1].content == "Plain content without tags"


def test_sanitize_items_html_clears_antibot_and_paywall_noise():
    items = [
        ContentItem(
            id="google_news:test:1",
            source_type=SourceType.GOOGLE_NEWS,
            title="AI safety report",
            url="https://example.com/cf",
            content="Performing security verification. This website uses a security service to protect against malicious bots.",
            published_at=datetime.now(timezone.utc),
        ),
        ContentItem(
            id="rss:nature:1",
            source_type=SourceType.RSS,
            title="New pulsar discovery",
            url="https://example.com/nature",
            content="Access options Access Nature and 54 other Nature Portfolio journals Subscribe to this journal",
            published_at=datetime.now(timezone.utc),
        ),
        ContentItem(
            id="rss:bbc:1",
            source_type=SourceType.RSS,
            title="Long valid article",
            url="https://example.com/bbc",
            content=("Normal news reporting about security and verification. " * 40).strip(),
            published_at=datetime.now(timezone.utc),
        ),
    ]

    cleaned_count = sanitize_items_html(items)

    assert cleaned_count == 2
    assert items[0].content == ""
    assert items[1].content == ""
    assert len(items[2].content or "") > 1500


def test_strip_inline_tool_refs_removes_leaked_ids():
    raw = (
        "价格处于 2024 年 8 月以来低位附近（tool-1-1、tool-1-2）。"
        "今年 9 月底签署了自愿性安全协议 (tool-2-1, tool-2-3)。"
        "另外补充说明 [see tool-3-1] 以及正常文本保持不变。"
    )
    cleaned = _strip_inline_tool_refs(raw)
    assert "tool-" not in cleaned
    assert cleaned == (
        "价格处于 2024 年 8 月以来低位附近。"
        "今年 9 月底签署了自愿性安全协议。"
        "另外补充说明 以及正常文本保持不变。"
    )
