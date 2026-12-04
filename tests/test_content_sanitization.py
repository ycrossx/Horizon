from datetime import datetime, timezone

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
