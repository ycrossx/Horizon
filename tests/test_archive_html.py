from pathlib import Path

from src.archive_html import build_html_archive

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
