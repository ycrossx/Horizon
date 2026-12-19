"""周报（Weekly）与月报（Monthly）二次蒸馏引擎。

基于 ``data/summaries/`` 中已筛选的高分日报（或周报）进行单次 LLM 二次压缩，
合并跨日连续事件、淘汰一次性快讯噪音，生成高密度周报与月报（Markdown + 静态 HTML），
并支持打包同期原始日报供外部 Agent 进一步分析。
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import date, datetime, timedelta, timezone
import html as html_lib
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Literal, Optional, Tuple

from dotenv import load_dotenv
import markdown as md_lib

from ._file_utils import _atomic_write_text
from .ai.client import AIClient, create_ai_client
from .storage.manager import StorageManager


PeriodType = Literal["weekly", "monthly"]

_DAILY_MD_RE = re.compile(r"^horizon-(\d{4}-\d{2}-\d{2})-([A-Za-z0-9_-]+)\.md$")
_WEEKLY_MD_RE = re.compile(r"^weekly-(\d{4}-W\d{2})-([A-Za-z0-9_-]+)\.md$")
_MONTHLY_MD_RE = re.compile(r"^monthly-(\d{4}-\d{2})-([A-Za-z0-9_-]+)\.md$")

_MAX_TOTAL_INPUT_CHARS = 28000
_MAX_SINGLE_DOC_CHARS = 4800

DEFAULT_WEEKLY_SYSTEM_PROMPT_ZH = (
    "你是资深科技、财经与地缘政治情报主编，负责将一周的每日精选简报二次蒸馏为高密度周报。\n"
    "严格要求：\n"
    "1. 严禁把日报内容机械拼接！必须合并跨多天的同一事件，呈现其完整演进脉络；\n"
    "2. 主动淘汰只火了一天、后续无影响的一次性快讯噪音；\n"
    "3. 保留关键事实、数字与原始链接（如有）；\n"
    "4. 输出规范的 Markdown，结构固定为：\n"
    "   - `# Horizon 周报：{period_id}（{start} ~ {end}）`\n"
    "   - `## 本周核心主线（Top 5-8）`（每条含：主线标题、演进脉络、核心影响）\n"
    "   - `## 分板块周度精华`（科技 / 财经 / 政经 / 深度博客，仅保留有实质变化的板块）\n"
    "   - `## 周末值得精读的深度内容与项目`（3-5 条，附原链接与推荐理由）"
)

DEFAULT_MONTHLY_SYSTEM_PROMPT_ZH = (
    "你是资深科技、财经与宏观趋势主编，负责将本月的周报/日报二次蒸馏为战略级月度复盘。\n"
    "严格要求：\n"
    "1. 绝不罗列细碎新闻！聚焦跨越整月的宏观主线演变、重大发布与里程碑；\n"
    "2. 区分真正改变格局的「信号」与已经退潮的「短期噪音」；\n"
    "3. 保留关键事实、里程碑日期与参考链接；\n"
    "4. 输出规范的 Markdown，结构固定为：\n"
    "   - `# Horizon 月报：{period_id}（{start} ~ {end}）`\n"
    "   - `## 本月格局演变与核心主线（Top 5）`\n"
    "   - `## 重大发布与关键里程碑`\n"
    "   - `## 信号与噪音复盘`\n"
    "   - `## 下月重点观察清单`"
)


def resolve_period_id(period: PeriodType, ref_date: Optional[date] = None) -> Tuple[str, date, date]:
    """根据参考日期计算周期标识与起止日期（含两端）。

    Returns:
        (period_id, start_date, end_date)
        - weekly: ("2026-W51", 周一, 周日)
        - monthly: ("2026-12", 月初, 月末)
    """
    target = ref_date or datetime.now(timezone.utc).date()
    if period == "weekly":
        iso_year, iso_week, iso_weekday = target.isocalendar()
        start = target - timedelta(days=iso_weekday - 1)
        end = start + timedelta(days=6)
        return f"{iso_year}-W{iso_week:02d}", start, end

    if period == "monthly":
        start = target.replace(day=1)
        if target.month == 12:
            next_month = target.replace(year=target.year + 1, month=1, day=1)
        else:
            next_month = target.replace(month=target.month + 1, day=1)
        end = next_month - timedelta(days=1)
        return f"{target.year}-{target.month:02d}", start, end

    raise ValueError(f"不支持的周期类型：{period}")


def parse_period_id_range(period_key: str) -> Tuple[PeriodType, str, date, date]:
    """解析 'weekly-2026-W51' 或 'monthly-2026-12' 为周期起止日期。"""
    m_w = re.fullmatch(r"weekly-(\d{4})-W(\d{2})", period_key)
    if m_w:
        year, week = int(m_w.group(1)), int(m_w.group(2))
        start = date.fromisocalendar(year, week, 1)
        end = start + timedelta(days=6)
        return "weekly", f"{year}-W{week:02d}", start, end

    m_m = re.fullmatch(r"monthly-(\d{4})-(\d{2})", period_key)
    if m_m:
        year, month = int(m_m.group(1)), int(m_m.group(2))
        ref = date(year, month, 1)
        pid, start, end = resolve_period_id("monthly", ref)
        return "monthly", pid, start, end

    raise ValueError(f"无效的周期标识：{period_key}")


def collect_period_sources(
    summaries_dir: Path,
    period: PeriodType,
    *,
    ref_date: Optional[date] = None,
    language: str = "zh",
) -> Dict[str, Any]:
    """收集指定周期内用于二次蒸馏的源文件列表。

    - 周报：收集该 ISO 周内的日报 ``horizon-YYYY-MM-DD-{lang}.md``；
      若该周无文件，回退查找 ``ref_date`` 往前 7 天内的日报。
    - 月报：优先收集该自然月内所有周报 ``weekly-YYYY-Www-{lang}.md``；
      若无周报则回退收集该月内全部日报。
    """
    period_id, start_date, end_date = resolve_period_id(period, ref_date)
    if not summaries_dir.is_dir():
        return {
            "period": period,
            "period_id": period_id,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "source_kind": "none",
            "files": [],
        }

    daily_files: List[Tuple[date, Path]] = []
    weekly_files: List[Tuple[date, Path]] = []

    for path in sorted(summaries_dir.iterdir()):
        if not path.is_file():
            continue
        m_d = _DAILY_MD_RE.match(path.name)
        if m_d and m_d.group(2).casefold() == language.casefold():
            try:
                d = date.fromisoformat(m_d.group(1))
                daily_files.append((d, path))
            except ValueError:
                pass
            continue

        m_w = _WEEKLY_MD_RE.match(path.name)
        if m_w and m_w.group(2).casefold() == language.casefold():
            try:
                y_str, w_str = m_w.group(1).split("-W")
                w_monday = date.fromisocalendar(int(y_str), int(w_str), 1)
                weekly_files.append((w_monday, path))
            except ValueError:
                pass

    if period == "weekly":
        matched = [p for d, p in daily_files if start_date <= d <= end_date]
        source_kind = "daily"
        if not matched:
            # 回退：取参考日往前 7 天内
            target = ref_date or datetime.now(timezone.utc).date()
            rolling_start = target - timedelta(days=6)
            matched = [p for d, p in daily_files if rolling_start <= d <= target]
    else:
        # 月报优先用本月周报（周一或周日落在本月内均算作本月周报）
        matched_weeks = [
            p
            for w_mon, p in weekly_files
            if (start_date <= w_mon <= end_date)
            or (start_date <= (w_mon + timedelta(days=6)) <= end_date)
        ]
        if matched_weeks:
            matched = matched_weeks
            source_kind = "weekly"
        else:
            matched = [p for d, p in daily_files if start_date <= d <= end_date]
            source_kind = "daily"

    return {
        "period": period,
        "period_id": period_id,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "source_kind": source_kind,
        "files": matched,
    }


def _build_prompts(
    period: PeriodType,
    period_id: str,
    start_date: str,
    end_date: str,
    source_docs: List[Tuple[str, str]],
    language: str,
    *,
    data_dir: Optional[Path] = None,
) -> Tuple[str, str]:
    """构造强约束的二次蒸馏 System / User Prompt（支持 data/prompts/{period}.md 覆盖）。"""
    is_zh = language.casefold().startswith("zh")
    custom_system = ""
    if data_dir is not None:
        custom_file = Path(data_dir) / "prompts" / f"{period}.md"
        if custom_file.is_file():
            try:
                custom_system = custom_file.read_text(encoding="utf-8").strip()
            except OSError:
                custom_system = ""

    if custom_system:
        system = (
            custom_system.replace("{period_id}", period_id)
            .replace("{start}", start_date)
            .replace("{end}", end_date)
        )
    elif period == "weekly":
        if is_zh:
            system = DEFAULT_WEEKLY_SYSTEM_PROMPT_ZH.format(
                period_id=period_id, start=start_date, end=end_date
            )
        else:
            system = (
                "You are a senior intelligence editor distilling a week of daily digests into a high-signal Weekly Review.\n"
                "Rules:\n"
                "1. Never concatenate daily items verbatim. Merge multi-day evolving stories into unified threads.\n"
                "2. Drop one-day transient noise. Keep key facts, figures, and source links.\n"
                "3. Output clean Markdown with sections: Top Threads (5-8), Sector Highlights, and Worth Reading This Weekend (3-5)."
            )
    else:
        if is_zh:
            system = DEFAULT_MONTHLY_SYSTEM_PROMPT_ZH.format(
                period_id=period_id, start=start_date, end=end_date
            )
        else:
            system = (
                "You are a senior macro and technology editor distilling a month of digests into a Monthly Review.\n"
                "Focus on structural shifts, major launches/milestones, signal vs. noise, and next month's watchlist."
            )

    # 拼装裁剪后的输入文档，控制总长度
    chunks: List[str] = []
    remaining = _MAX_TOTAL_INPUT_CHARS
    per_doc_cap = min(_MAX_SINGLE_DOC_CHARS, max(1200, _MAX_TOTAL_INPUT_CHARS // max(1, len(source_docs))))

    for name, content in source_docs:
        if remaining <= 400:
            break
        snippet = content.strip()
        if len(snippet) > per_doc_cap:
            snippet = snippet[: per_doc_cap - 20].rstrip() + "\n...(内容已截断)"
        if len(snippet) > remaining:
            snippet = snippet[: remaining - 20].rstrip() + "\n...(内容已截断)"
        chunks.append(f"=== 来源文档：{name} ===\n{snippet}")
        remaining -= len(snippet)

    user = (
        f"周期类型：{period}\n"
        f"周期范围：{period_id}（{start_date} 至 {end_date}）\n"
        f"输入文档数：{len(source_docs)} 份\n\n"
        + "\n\n".join(chunks)
    )
    return system, user


def render_periodic_html(title: str, markdown_text: str, *, period_label: str) -> str:
    """将周报/月报 Markdown 渲染为零 CDN 依赖的暗/亮双主题 HTML 页面。"""
    body_html = md_lib.markdown(
        markdown_text,
        extensions=["extra", "sane_lists", "nl2br"],
    )
    safe_title = html_lib.escape(title)
    safe_label = html_lib.escape(period_label)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{safe_title}</title>
<style>
  :root {{
    --bg: #0b0f17; --surface: #121926; --border: #25324a;
    --text: #e7eef8; --muted: #8fa2be; --accent: #4f8cff;
  }}
  @media (prefers-color-scheme: light) {{
    :root {{
      --bg: #f5f7fb; --surface: #ffffff; --border: #dde4ef;
      --text: #141c2b; --muted: #5a6a82; --accent: #2563eb;
    }}
  }}
  body {{
    margin: 0; background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    line-height: 1.75; padding: 28px 18px 60px;
  }}
  main {{
    max-width: 860px; margin: 0 auto; background: var(--surface);
    border: 1px solid var(--border); border-radius: 14px; padding: 30px 34px;
  }}
  .meta-bar {{
    font-size: 12px; color: var(--muted); margin-bottom: 16px;
    padding-bottom: 12px; border-bottom: 1px solid var(--border);
  }}
  h1 {{ font-size: 24px; margin-top: 0; }}
  h2 {{ font-size: 18px; margin-top: 28px; border-bottom: 1px solid var(--border); padding-bottom: 6px; }}
  h3 {{ font-size: 15px; margin-top: 20px; }}
  a {{ color: var(--accent); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  blockquote {{
    margin: 12px 0; padding: 8px 14px; border-left: 3px solid var(--accent);
    background: rgba(79, 140, 255, 0.08); border-radius: 0 8px 8px 0;
  }}
  code {{
    background: rgba(148, 163, 184, 0.16); padding: 2px 5px; border-radius: 4px; font-size: 90%;
  }}
  ul, ol {{ padding-left: 22px; }}
  li {{ margin-bottom: 6px; }}
</style>
</head>
<body>
  <main>
    <div class="meta-bar">Horizon 周期二次蒸馏报告 · {safe_label}</div>
    {body_html}
  </main>
</body>
</html>"""


def list_periodic_reports(data_dir: Path) -> List[Dict[str, Any]]:
    """列出已生成的全部周报与月报（按周期倒序）。"""
    summaries_dir = data_dir / "summaries"
    archive_dir = data_dir / "archive"
    reports: List[Dict[str, Any]] = []

    if not summaries_dir.is_dir():
        return reports

    for path in sorted(summaries_dir.iterdir(), reverse=True):
        if not path.is_file() or path.suffix.lower() != ".md":
            continue
        m_w = _WEEKLY_MD_RE.match(path.name)
        m_m = _MONTHLY_MD_RE.match(path.name)
        if not m_w and not m_m:
            continue

        period: PeriodType = "weekly" if m_w else "monthly"
        pid = (m_w or m_m).group(1)  # type: ignore[union-attr]
        lang = (m_w or m_m).group(2)  # type: ignore[union-attr]
        html_name = path.with_suffix(".html").name
        has_html = (archive_dir / html_name).is_file()
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()

        reports.append(
            {
                "period": period,
                "period_id": pid,
                "period_key": f"{period}-{pid}",
                "language": lang,
                "md_file": path.name,
                "html_file": html_name if has_html else None,
                "updated_at": mtime,
            }
        )

    reports.sort(key=lambda r: (r["period_id"], r["period"]), reverse=True)
    return reports


async def generate_periodic_digest(
    data_dir: Path,
    period: PeriodType,
    *,
    config_path: Optional[Path] = None,
    ref_date: Optional[date] = None,
    language: Optional[str] = None,
    ai_client: Optional[AIClient] = None,
) -> Dict[str, Any]:
    """执行一次周报或月报二次蒸馏并落盘 MD + HTML。"""
    storage = StorageManager(
        data_dir=str(data_dir),
        config_path=str(config_path) if config_path else None,
    )
    cfg = storage.load_config()
    eff_lang = (language or (cfg.ai.languages[0] if cfg.ai.languages else "zh")).strip()

    collected = collect_period_sources(
        storage.summaries_dir,
        period,
        ref_date=ref_date,
        language=eff_lang,
    )
    files: List[Path] = collected["files"]
    if not files:
        period_cn = "周报" if period == "weekly" else "月报"
        raise ValueError(
            f"周期 {collected['period_id']}（{collected['start_date']} ~ {collected['end_date']}）"
            f"内未找到可用于生成{period_cn}的日报/周报文件（语言：{eff_lang}）。"
        )

    source_docs = [(p.name, p.read_text(encoding="utf-8")) for p in files]
    system_prompt, user_prompt = _build_prompts(
        period,
        collected["period_id"],
        collected["start_date"],
        collected["end_date"],
        source_docs,
        eff_lang,
        data_dir=data_dir,
    )

    client = ai_client or create_ai_client(cfg.ai)
    markdown_body = (await client.complete(system=system_prompt, user=user_prompt)).strip()
    if not markdown_body:
        raise RuntimeError("AI 未返回有效的周期总结内容")

    # 补充来源说明尾注，方便溯源
    source_footer = (
        f"\n\n---\n\n*本报告由 Horizon 基于 {len(files)} 份{collected['source_kind']}文档二次蒸馏生成："
        + "、".join(p.name for p in files)
        + "*\n"
    )
    full_md = markdown_body + source_footer

    prefix = "weekly" if period == "weekly" else "monthly"
    md_name = f"{prefix}-{collected['period_id']}-{eff_lang}.md"
    html_name = f"{prefix}-{collected['period_id']}-{eff_lang}.html"

    md_path = storage.summaries_dir / md_name
    archive_dir = data_dir / "archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    html_path = archive_dir / html_name

    _atomic_write_text(md_path, full_md)
    title = f"Horizon {'周报' if period == 'weekly' else '月报'} {collected['period_id']}"
    html_content = render_periodic_html(
        title,
        full_md,
        period_label=f"{collected['period_id']} ({collected['start_date']} ~ {collected['end_date']})",
    )
    _atomic_write_text(html_path, html_content)

    return {
        "period": period,
        "period_id": collected["period_id"],
        "period_key": f"{prefix}-{collected['period_id']}",
        "start_date": collected["start_date"],
        "end_date": collected["end_date"],
        "language": eff_lang,
        "source_kind": collected["source_kind"],
        "source_count": len(files),
        "source_files": [p.name for p in files],
        "md_file": md_name,
        "html_file": html_name,
    }


def main(argv: Optional[List[str]] = None) -> int:
    """horizon-digest 命令行入口（适合家庭服务器 cron 定时运行）。"""
    parser = argparse.ArgumentParser(description="生成 Horizon 周报或月报二次蒸馏总结")
    parser.add_argument(
        "--period",
        choices=["weekly", "monthly"],
        required=True,
        help="周期类型：weekly（周报）或 monthly（月报）",
    )
    parser.add_argument("--date", default=None, help="参考日期 YYYY-MM-DD（默认今天 UTC）")
    parser.add_argument("--lang", default=None, help="输出语言代码（默认取 config.ai.languages 首项）")
    parser.add_argument("--data-dir", type=Path, default=Path("data"), help="数据目录（默认 ./data）")
    parser.add_argument("--config", type=Path, default=None, help="配置文件路径")
    parser.add_argument("--env-file", type=Path, default=Path(".env"), help=".env 路径")
    args = parser.parse_args(argv)

    if args.env_file and args.env_file.is_file():
        load_dotenv(args.env_file, override=False)

    ref_d = date.fromisoformat(args.date) if args.date else None
    try:
        result = asyncio.run(
            generate_periodic_digest(
                args.data_dir,
                args.period,
                config_path=args.config,
                ref_date=ref_d,
                language=args.lang,
            )
        )
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    print(
        f"[OK] Generated {result['period']} digest {result['period_id']} "
        f"from {result['source_count']} files -> data/summaries/{result['md_file']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
