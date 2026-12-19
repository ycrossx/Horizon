from datetime import datetime, timezone
from pathlib import Path

from src.archive_html import build_html_archive, build_raw_archive_page
from src.models import (
    ClassificationResult,
    ContentAnalysis,
    ContentItem,
    ProcessingResult,
    SourceType,
)

_SAMPLE_DAY1 = """# Horizon 每日资讯 · 2026-12-03

> 从 120 条内容中筛选出 2 条重要资讯。

---

## 财经新闻

<a id="item-finance-news-1"></a>
### [美联储公布最新利率决议](https://example.com/fed) ⭐️ 9.0/10

美联储宣布维持利率不变，市场关注后续通胀走势。

**标签**: `#Fed`, `#interest rates`

---

## 科技新闻

<a id="item-tech-news-1"></a>
### [开源大模型发布新版本](https://example.com/llm) ⭐️ 8.0/10

新模型在推理效率上提升 40%，支持端侧部署。

**标签**: `#LLM`, `#OpenSource`
"""

_SAMPLE_DAY2 = """# Horizon 每日资讯 · 2026-12-04

> 从 180 条内容中筛选出 1 条重要资讯。

---

## 全球政治

<a id="item-politics-news-1"></a>
### [区域安全峰会达成停火框架 </script>](https://example.com/summit) ⭐️ 8.5/10

多国代表在峰会上就关键航道安全达成阶段性共识。

**标签**: `#geopolitics`, `#summit`
"""


def test_build_html_archive_generates_index_and_issue_pages(tmp_path: Path):
    summaries_dir = tmp_path / "summaries"
    archive_dir = tmp_path / "archive"
    summaries_dir.mkdir()

    (summaries_dir / "horizon-2026-12-03-zh.md").write_text(_SAMPLE_DAY1, encoding="utf-8")
    (summaries_dir / "horizon-2026-12-04-zh.md").write_text(_SAMPLE_DAY2, encoding="utf-8")

    index_path, pages = build_html_archive(summaries_dir, archive_dir)

    assert index_path == archive_dir / "index.html"
    assert index_path.exists()
    assert len(pages) == 2

    page_day2 = (archive_dir / "horizon-2026-12-04-zh.html").read_text(encoding="utf-8")
    page_day1 = (archive_dir / "horizon-2026-12-03-zh.html").read_text(encoding="utf-8")
    index_html = index_path.read_text(encoding="utf-8")

    # 最新一期链接到上一期，较早一期链接到下一期
    assert 'href="horizon-2026-12-03-zh.html"' in page_day2
    assert 'href="horizon-2026-12-04-zh.html"' in page_day1

    # 索引页包含全部两期与跨期搜索条目，且正确转义 </script>
    assert "horizon-2026-12-04-zh.html" in index_html
    assert "horizon-2026-12-03-zh.html" in index_html
    assert "美联储公布最新利率决议" in index_html
    assert "开源大模型发布新版本" in index_html
    assert "区域安全峰会达成停火框架" in index_html
    assert "</script>" not in index_html.split("const records = ")[1].split(";\n")[0]

    # 单期页包含顶部核心重点、紧凑列表和详情抽屉
    assert 'id="highlightsSection"' in page_day1
    assert 'id="detailDrawer"' in page_day1
    assert 'id="viewModeBtn"' in page_day1


def test_archive_html_parses_blocks_and_folds_secondary_items(tmp_path: Path):
    summaries_dir = tmp_path / "summaries"
    archive_dir = tmp_path / "archive"
    summaries_dir.mkdir()

    items_md = []
    for i in range(1, 10):
        score = "9.0" if i == 1 else "7.0"
        items_md.append(
            f'<a id="item-finance-news-{i}"></a>\n'
            f"### [测试财经条目 {i}](https://example.com/{i}) ⭐️ {score}/10\n\n"
            f"这是第 {i} 条摘要内容。\n\n"
            f"rss · CNBC · 12月4日 06:0{i}\n\n"
            f"**「背景」** 这是第 {i} 条背景信息。\n\n"
            f"**「影响」** 这是第 {i} 条影响分析。\n\n"
            f"**标签**: `#finance`, `#item{i}`\n\n---\n"
        )
    md = (
        "# Horizon 每日速递 - 2026-12-05\n\n"
        "> 从 100 条内容中筛选出 9 条重要资讯。\n\n"
        "---\n\n"
        "## 财经新闻\n\n"
        + "\n".join(items_md)
    )
    (summaries_dir / "horizon-2026-12-05-zh.md").write_text(md, encoding="utf-8")

    _, pages = build_html_archive(summaries_dir, archive_dir)
    page_html = pages[0].read_text(encoding="utf-8")

    # 超过 6 条的低分条目应折叠为次要资讯
    assert "展开其余 3 条次要资讯" in page_html
    assert "secondary-list hidden" in page_html
    # 抽屉数据应完整保留背景与影响块
    assert "这是第 1 条背景信息。" in page_html
    assert "这是第 1 条影响分析。" in page_html


def test_build_raw_archive_page_tiers_and_links_with_summary(tmp_path: Path):
    summaries_dir = tmp_path / "summaries"
    archive_dir = tmp_path / "archive"
    summaries_dir.mkdir()
    (summaries_dir / "horizon-2026-12-03-zh.md").write_text(_SAMPLE_DAY1, encoding="utf-8")

    def _mk(item_id: str, title: str, score: float | None, summary: str = "") -> ContentItem:
        analysis = (
            ContentAnalysis(score=score, reason="reason-" + item_id, summary=summary, tags=["t1"])
            if score is not None
            else None
        )
        return ContentItem(
            id=item_id,
            source_type=SourceType.RSS,
            title=title,
            url=f"https://example.com/{item_id}",
            content=f"原始正文-{item_id}",
            published_at=datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc),
            processing=ProcessingResult(
                classification=ClassificationResult(profile="finance-news", method="source_override"),
                analysis=analysis,
            ),
        )

    items = [
        _mk("imp", "重要新闻标题", 9.0, "重要新闻完整简评"),
        _mk("sec", "次重要新闻标题", 7.0, "次重要单行简评"),
        _mk("min", "不重要新闻标题", 4.5, "不重要简评不应直接平铺在列表"),
        _mk("dup", "被去重保留的新闻标题", None),
    ]
    raw_path = build_raw_archive_page(
        "2026-12-03",
        items,
        selected_ids={"imp"},
        dedup_removed_ids={"dup"},
        profile_names={"finance-news": {"zh": "财经新闻"}},
        archive_dir=archive_dir,
        summary_html_filename="horizon-2026-12-03-zh.html",
    )
    assert raw_path == archive_dir / "raw-2026-12-03.html"
    raw_html = raw_path.read_text(encoding="utf-8")

    # 三档标题区块完整存在
    assert "重要资讯（完整展示）" in raw_html
    assert "次重要资讯（精简展示）" in raw_html
    assert "不重要及去重保留（仅标题）" in raw_html
    assert "已入选深度总结" in raw_html
    assert "去重保留" in raw_html
    # 重要/次重要/不重要条目都在页面中，且原始正文保留在抽屉 JSON 里
    assert "重要新闻完整简评" in raw_html
    assert "次重要单行简评" in raw_html
    assert "原始正文-dup" in raw_html

    # 重新构建日报归档后，日报页和索引页应自动带出 raw-2026-12-03.html 跳转按钮
    index_path, pages = build_html_archive(summaries_dir, archive_dir)
    assert 'href="raw-2026-12-03.html"' in pages[0].read_text(encoding="utf-8")
    assert 'href="raw-2026-12-03.html"' in index_path.read_text(encoding="utf-8")


