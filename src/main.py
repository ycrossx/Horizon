"""CLI entry point for Horizon."""

import argparse
import asyncio
import shlex
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console

from ._cli import add_data_dir_arguments, add_log_level_argument
from .agent_export import write_agent_prompt_pack
from .console_icons import get_icons
from .logging_config import configure_logging
from .item_dump import (
    print_fetch_report,
    print_items,
    write_items_html,
    write_items_jsonl,
)
from .storage.manager import ConfigError, StorageManager
from .orchestrator import HorizonOrchestrator
from .processing import pre_classify_items, pre_dedup_by_title, sanitize_items_html
from .collection_window import collection_hours
from .models import AIProvider


console = Console(stderr=True)


def print_banner():
    """Print the application banner."""
    banner = r"""
[bold blue]
  _    _            _
 | |  | |          (_)
 | |__| | ___  _ __ _ ___  ___  _ __
 |  __  |/ _ \| '__| |_  / / _ \| '_ \
 | |  | | (_) | |  | |/ / | (_) | | | |
 |_|  |_|\___/|_|  |_/___| \___/|_| |_|
[/bold blue]
[cyan]  AI-Driven Information Aggregation System[/cyan]
    """
    console.print(banner)


def _hours_argument(value: str) -> int:
    """Parse the CLI override. Positivity is checked later, once, with the config value."""
    try:
        return int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid int value: {value!r}") from exc


def main():
    """Main CLI entry point."""
    configure_logging(console)
    print_banner()
    icons = get_icons()

    parser = argparse.ArgumentParser(description="Horizon - AI-Driven Information Aggregation System")
    parser.add_argument("--hours", type=_hours_argument, help="Force fetch from last N hours")
    parser.add_argument(
        "--mode",
        choices=("api", "agent"),
        default="api",
        help=(
            "Execution mode: 'api' (default) runs full AI scoring/summarization via configured API; "
            "'agent' runs fetch/clean/classify/pre-dedup only and exports a standalone HTML preview "
            "plus an Agent prompt pack for local agents (e.g. Gemini, Codex)."
        ),
    )
    parser.add_argument(
        "--dump-items",
        action="store_true",
        help="Fetch only, print every item, write output/items-*.jsonl, skip AI stages",
    )
    add_data_dir_arguments(parser)
    add_log_level_argument(parser)
    args = parser.parse_args()

    configure_logging(console, level=args.log_level)

    try:
        # Load environment variables from .env file
        load_dotenv()

        data_dir = Path(args.data_dir)

        # Initialize storage manager
        storage = StorageManager(data_dir=str(data_dir), config_path=args.config)

        # Load configuration
        try:
            config = storage.load_config()
        except FileNotFoundError:
            console.print(
                f"[bold red]{icons['error']} Configuration file not found![/bold red]\n"
            )
            console.print(f"Expected config: [cyan]{storage.config_path}[/cyan]\n")

            example_path = data_dir / "config.example.json"
            if not example_path.exists():
                example_path = Path("data/config.example.json")
            if example_path.exists():
                target_parent = storage.config_path.parent
                if target_parent != Path("."):
                    console.print(
                        f"Create the destination directory:\n"
                        f"  [cyan]mkdir -p {shlex.quote(str(target_parent))}[/cyan]\n"
                    )
                console.print(
                    f"Copy the example config and edit it:\n"
                    f"  [cyan]cp {shlex.quote(str(example_path))} "
                    f"{shlex.quote(str(storage.config_path))}[/cyan]\n"
                )
            if args.config is None and data_dir == Path("data"):
                console.print(
                    "Or run [bold cyan]uv run horizon-wizard[/bold cyan] to launch the interactive setup wizard.\n"
                )
            sys.exit(1)
        except ConfigError as e:
            console.print(
                f"[bold red]{icons['error']} Error loading configuration: {e}[/bold red]"
            )
            sys.exit(1)
        except Exception as e:
            console.print(
                f"[bold red]{icons['error']} Error loading configuration: {e}[/bold red]"
            )
            sys.exit(1)

        icons = get_icons(config.display.icon_style)
        if config.ai.provider == AIProvider.OPENAI_CHATGPT:
            from .ai.chatgpt_auth import MANAGE_USAGE_URL
            console.print(f"Using ChatGPT plan. Manage usage: {MANAGE_USAGE_URL}")

        # Config value and CLI override meet here. The orchestrator receives the int.
        try:
            window = collection_hours(config.collection.time_window_hours, args.hours)
        except ValueError as exc:
            console.print(f"[bold red]{icons['error']} {exc}[/bold red]")
            sys.exit(2)

        orchestrator = HorizonOrchestrator(config, storage, console=console)

        if args.dump_items or args.mode == "agent":
            since = datetime.now(timezone.utc) - timedelta(hours=window)
            items = asyncio.run(orchestrator.fetch_all_sources(since))
            items = orchestrator.merge_cross_source_duplicates(items)
            sanitize_items_html(items)
            pre_classify_items(items, orchestrator.profiles)
            items, title_dedup_removed = pre_dedup_by_title(items)
            report = orchestrator.last_fetch_report
            print_fetch_report(report, console)
            if args.dump_items:
                print_items(items, console)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            output_path = Path("output") / f"items-{stamp}.jsonl"
            written = write_items_jsonl(items, output_path)
            html_path = write_items_html(
                items,
                report,
                output_path.with_suffix(".html"),
                window_hours=window,
                jsonl_name=output_path.name,
            )
            if args.mode == "agent":
                primary_lang = config.ai.languages[0] if config.ai.languages else "zh"
                pack_path = write_agent_prompt_pack(
                    items,
                    config,
                    orchestrator.profiles,
                    Path("output") / f"agent-prompt-{stamp}.md",
                    language=primary_lang,
                    html_report_name=html_path.name,
                )
                console.print(
                    f"\n[bold green]{icons['success']} Agent export ready (0 API calls)[/bold green]\n"
                    f"  • 预去重合并: {title_dedup_removed} 条，保留 {written} 条候选资讯\n"
                    f"  • 分类预览网页: [cyan]{html_path}[/cyan]\n"
                    f"  • 原始数据 JSONL: [cyan]{output_path}[/cyan]\n"
                    f"  • 本地 Agent 指令包: [cyan]{pack_path}[/cyan]\n"
                    f"  • 提示: 将指令包交给 Gemini/Codex 生成日报后，运行 [bold]python -m src.archive_html[/bold] 即可并入局域网历史归档。"
                )
            else:
                console.print(
                    f"\n[bold]{written} items written to {output_path}[/bold]\n"
                    f"[bold]HTML report: {html_path}[/bold]"
                )
            sys.exit(1 if report and report.all_failed else 0)

        asyncio.run(orchestrator.run(force_hours=window))

    except KeyboardInterrupt:
        console.print(f"\n[yellow]{icons['warning']} Interrupted by user[/yellow]")
        sys.exit(0)
    except Exception as e:
        console.print(f"\n[bold red]{icons['error']} Fatal error: {e}[/bold red]")
        console.print_exception()
        sys.exit(1)


if __name__ == "__main__":
    main()
