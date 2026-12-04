import asyncio
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from src.ai.classifier import ContentClassifier
from src.models import ContentItem, SourceType
from src.processing import ProfileRegistry, pre_classify_items


PROFILES = ProfileRegistry.load(
    Path(__file__).resolve().parents[1] / "profiles",
    "tech-news",
)


def _make_item(
    *,
    item_id: str,
    title: str,
    content: str = "",
    profile=None,
    category: str | None = None,
) -> ContentItem:
    metadata = {"category": category} if category else {}
    return ContentItem(
        id=item_id,
        source_type=SourceType.RSS,
        title=title,
        url="https://example.com/news",
        content=content,
        published_at=datetime.now(timezone.utc),
        profile=profile,
        metadata=metadata,
    )


def test_pre_classify_items_routes_three_domains_and_skips_ai():
    items = [
        _make_item(
            item_id="rss:test:1",
            title="ECB holds interest rates steady amid cooling inflation",
            profile="finance-news",
        ),
        _make_item(
            item_id="rss:test:2",
            title="New open-source semiconductor compiler speeds up GPU kernels",
            profile="auto",
        ),
        _make_item(
            item_id="rss:test:3",
            title="UN Security Council votes on new ceasefire resolution and sanctions",
            profile=None,
        ),
        _make_item(
            item_id="rss:test:4",
            title="Federal Reserve signals cautious stance on rate cuts",
            profile=["tech-news", "finance-news"],
        ),
    ]

    counts = pre_classify_items(items, PROFILES)

    assert counts == {
        "finance-news": 2,
        "tech-news": 1,
        "politics-news": 1,
    }
    assert items[0].profile == "finance-news"
    assert items[1].profile == "tech-news"
    assert items[2].profile == "politics-news"
    assert items[3].profile == "finance-news"

    for item in items:
        assert item.processing is not None
        assert item.processing.classification.method == "source_override"

    # 验证后续 ContentClassifier.resolve 不会触发 AI 调用（无 complete 方法的占位对象）
    classifier = ContentClassifier(SimpleNamespace(), PROFILES)
    for item in items:
        resolved = asyncio.run(classifier.resolve(item))
        assert resolved.id == item.profile
