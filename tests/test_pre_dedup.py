from datetime import datetime, timezone

from src.models import ContentItem, SourceType
from src.processing import pre_dedup_by_title


def _item(item_id: str, title: str, content: str, profile: str = "politics-news") -> ContentItem:
    return ContentItem(
        id=item_id,
        source_type=SourceType.RSS,
        title=title,
        url=f"https://example.com/{item_id}",
        content=content,
        profile=profile,
        published_at=datetime.now(timezone.utc),
    )


def test_pre_dedup_by_title_keeps_richer_content_within_same_profile():
    items = [
        _item(
            "1",
            "Jensen Huang says Nvidia AI chips were smuggled into China during Senate hearing",
            "Short summary",
            profile="politics-news",
        ),
        _item(
            "2",
            "Nvidia CEO Jensen Huang testifies at Senate hearing on AI chips smuggled into China",
            "Full detailed article body with concrete testimony and policy context. " * 20,
            profile="politics-news",
        ),
        _item(
            "3",
            "Nvidia CEO Jensen Huang testifies at Senate hearing on AI chips smuggled into China",
            "Finance angle report",
            profile="finance-news",
        ),
    ]

    deduped, removed = pre_dedup_by_title(items)

    assert removed == 1
    assert len(deduped) == 2
    assert deduped[0].id == "2"
    assert deduped[1].id == "3"


def test_pre_dedup_by_title_handles_chinese_titles():
    items = [
        _item("zh1", "欧洲央行宣布维持关键利率不变以应对通胀风险", "简讯", profile="finance-news"),
        _item("zh2", "欧洲央行宣布维持关键利率不变，重点应对通胀风险", "完整长文分析" * 30, profile="finance-news"),
    ]

    deduped, removed = pre_dedup_by_title(items)

    assert removed == 1
    assert len(deduped) == 1
    assert deduped[0].id == "zh2"
