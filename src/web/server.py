"""Horizon 家庭服务器 Web 控制台服务端（Starlette + Uvicorn）。"""

from __future__ import annotations

import argparse
import asyncio
from datetime import date, datetime, timezone
import io
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional
import zipfile

from dotenv import load_dotenv
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from starlette.routing import Route

from ..health import summarize_health
from ..periodic_digest import (
    generate_periodic_digest,
    list_periodic_reports,
    parse_period_id_range,
    render_periodic_html,
)
from ..trackers.github_top import run_github_tracker
from ..trackers.product_hunt import run_product_hunt_tracker
from ..trackers.starter_story import run_starter_story_tracker
from ..trackers.store import (
    load_snapshot,
    load_tracker_config,
    save_tracker_config,
)
from .auth import SESSION_COOKIE_NAME, WebAuthManager, WebAuthNotConfiguredError
from .config_api import (
    apply_config_patch,
    build_config_view,
    load_raw_config,
    toggle_source_by_health_key,
    update_env_secrets,
)
from .prompts_api import (
    list_prompts,
    read_prompt,
    restore_prompt_backup,
    save_prompt,
)
from .ui import render_console_html, render_login_html


_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
_EXACT_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_PUBLIC_PATHS = frozenset({"/login", "/api/auth/login", "/api/auth/status", "/healthz"})


def _resolve_safe_child(base_dir: Path, filename: str) -> Optional[Path]:
    """确保目标文件严格位于 base_dir 下，阻断路径穿越攻击。"""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    if not _SAFE_FILENAME_RE.fullmatch(filename):
        return None
    base = base_dir.resolve()
    candidate = (base / filename).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    return candidate


def _collect_archive_issues(data_dir: Path) -> Dict[str, Any]:
    """扫描 data/archive 与 data/summaries，按日期倒序汇总可浏览与可下载的产物。"""
    archive_dir = data_dir / "archive"
    summaries_dir = data_dir / "summaries"
    issues: Dict[str, Dict[str, Any]] = {}

    def _ensure_issue(date_str: str) -> Dict[str, Any]:
        return issues.setdefault(
            date_str,
            {
                "date": date_str,
                "html_files": [],
                "raw_html": None,
                "md_files": [],
                "jsonl_files": [],
            },
        )

    if archive_dir.is_dir():
        for path in sorted(archive_dir.iterdir()):
            if not path.is_file() or path.suffix.lower() != ".html":
                continue
            if path.name == "index.html" or path.name.startswith(("weekly-", "monthly-")):
                continue
            m = _DATE_RE.search(path.name)
            if not m:
                continue
            entry = _ensure_issue(m.group(1))
            if path.name.startswith("raw-"):
                entry["raw_html"] = path.name
            else:
                entry["html_files"].append(path.name)

    if summaries_dir.is_dir():
        for path in sorted(summaries_dir.iterdir()):
            if not path.is_file() or path.name.startswith(("weekly-", "monthly-")):
                continue
            m = _DATE_RE.search(path.name)
            if not m:
                continue
            entry = _ensure_issue(m.group(1))
            suffix = path.suffix.lower()
            if suffix == ".md":
                entry["md_files"].append(path.name)
            elif suffix == ".jsonl":
                entry["jsonl_files"].append(path.name)

    # 也检查 data/ 根目录及 data/debug/ 下的 jsonl（如有）
    for extra_dir in (data_dir,):
        if not extra_dir.is_dir():
            continue
        for path in sorted(extra_dir.iterdir()):
            if not path.is_file() or path.suffix.lower() != ".jsonl":
                continue
            m = _DATE_RE.search(path.name)
            if not m:
                continue
            entry = _ensure_issue(m.group(1))
            if path.name not in entry["jsonl_files"]:
                entry["jsonl_files"].append(path.name)

    sorted_issues = sorted(issues.values(), key=lambda x: x["date"], reverse=True)
    return {
        "has_index": (archive_dir / "index.html").is_file(),
        "issues": sorted_issues,
        "periodic": list_periodic_reports(data_dir),
    }


def _build_period_zip(data_dir: Path, period_key: str) -> Optional[bytes]:
    """将指定周/月的周期总结及同期全部日报打包为 ZIP（便于交给外部 Agent 分析）。"""
    try:
        _period, _pid, start_d, end_d = parse_period_id_range(period_key)
    except ValueError:
        return None

    files_to_pack: List[tuple[str, Path]] = []
    summaries_dir = data_dir / "summaries"
    archive_dir = data_dir / "archive"

    if summaries_dir.is_dir():
        for path in sorted(summaries_dir.iterdir()):
            if not path.is_file():
                continue
            if path.name.startswith(f"{period_key}-"):
                files_to_pack.append((f"periodic/{path.name}", path))
                continue
            m = _DATE_RE.search(path.name)
            if m and path.name.startswith("horizon-") and path.suffix.lower() == ".md":
                try:
                    d = date.fromisoformat(m.group(1))
                    if start_d <= d <= end_d:
                        files_to_pack.append((f"daily/{path.name}", path))
                except ValueError:
                    pass

    if archive_dir.is_dir():
        for path in sorted(archive_dir.iterdir()):
            if path.is_file() and path.name.startswith(f"{period_key}-") and path.suffix.lower() == ".html":
                files_to_pack.append((f"periodic/{path.name}", path))

    if not files_to_pack:
        return None

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, file_path in files_to_pack:
            zf.write(file_path, arcname=arcname)
    return buf.getvalue()


def _build_issue_zip(data_dir: Path, date_str: str) -> Optional[bytes]:
    """将指定日期的所有日报产物（md / html / raw html / jsonl）内存打包为 ZIP。"""
    if not _EXACT_DATE_RE.fullmatch(date_str):
        return None

    files_to_pack: List[tuple[str, Path]] = []
    archive_dir = data_dir / "archive"
    summaries_dir = data_dir / "summaries"

    if archive_dir.is_dir():
        for path in sorted(archive_dir.iterdir()):
            if path.is_file() and date_str in path.name and path.suffix.lower() == ".html":
                files_to_pack.append((f"archive/{path.name}", path))

    if summaries_dir.is_dir():
        for path in sorted(summaries_dir.iterdir()):
            if path.is_file() and date_str in path.name and path.suffix.lower() in {".md", ".jsonl"}:
                files_to_pack.append((f"summaries/{path.name}", path))

    for path in sorted(data_dir.iterdir()) if data_dir.is_dir() else []:
        if path.is_file() and date_str in path.name and path.suffix.lower() == ".jsonl":
            files_to_pack.append((path.name, path))

    if not files_to_pack:
        return None

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, file_path in files_to_pack:
            zf.write(file_path, arcname=arcname)
    return buf.getvalue()


def _get_configured_proxy(config_path: Path) -> Optional[str]:
    try:
        raw = load_raw_config(config_path)
    except Exception:
        return None
    net = raw.get("network")
    if isinstance(net, dict):
        proxy = str(net.get("proxy") or "").strip()
        return proxy or None
    return None


def _client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def create_app(
    *,
    data_dir: Optional[Path] = None,
    config_path: Optional[Path] = None,
    env_path: Optional[Path] = None,
    project_root: Optional[Path] = None,
    auth_manager: Optional[WebAuthManager] = None,
) -> Starlette:
    """构建 Horizon 家庭服务器 Web 控制台 Starlette 应用。"""
    root = Path(project_root or Path.cwd()).resolve()
    d_dir = Path(data_dir or (root / "data")).resolve()
    c_path = Path(config_path or (d_dir / "config.json")).resolve()
    e_path = Path(env_path or (root / ".env")).resolve()

    if auth_manager is None:
        if e_path.is_file():
            load_dotenv(e_path, override=False)
        auth = WebAuthManager.from_env()
    else:
        auth = auth_manager

    class AuthMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next: Any) -> Response:
            path = request.url.path
            if path in _PUBLIC_PATHS:
                return await call_next(request)

            token = request.cookies.get(SESSION_COOKIE_NAME)
            if auth.verify_session_token(token):
                return await call_next(request)

            if path.startswith("/api/"):
                return JSONResponse({"error": "未登录或会话已过期，请先登录"}, status_code=401)
            return RedirectResponse(url="/login", status_code=302)

    # 每日扫描后台任务状态（进程级单实例防并发）
    scan_state: Dict[str, Any] = {
        "status": "idle",  # idle | running | success | failed
        "started_at": None,
        "finished_at": None,
        "exit_code": None,
        "pid": None,
        "error": None,
        "log_file": str(d_dir / "logs" / "daily-scan.log"),
    }
    scan_lock = asyncio.Lock()

    def _read_log_tail(max_lines: int = 80) -> str:
        log_path = Path(scan_state["log_file"])
        if not log_path.is_file():
            return ""
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(lines[-max_lines:])
        except OSError:
            return ""

    async def _run_daily_scan_subprocess() -> None:
        log_path = Path(scan_state["log_file"])
        log_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            sys.executable,
            "-m",
            "src.main",
            "--mode",
            "api",
            "--config",
            str(c_path),
            "--data-dir",
            str(d_dir),
        ]
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        try:
            with log_path.open("w", encoding="utf-8") as log_fh:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    cwd=str(root),
                    env=env,
                    stdout=log_fh,
                    stderr=asyncio.subprocess.STDOUT,
                )
                scan_state["pid"] = proc.pid
                rc = await proc.wait()
            scan_state["exit_code"] = rc
            scan_state["status"] = "success" if rc == 0 else "failed"
            scan_state["error"] = None if rc == 0 else f"进程退出码 {rc}"
        except Exception as exc:
            scan_state["status"] = "failed"
            scan_state["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            scan_state["finished_at"] = datetime.now(timezone.utc).isoformat()
            scan_state["pid"] = None

    async def api_daily_scan_status(_request: Request) -> Response:
        return JSONResponse(
            {
                **scan_state,
                "log_tail": _read_log_tail(),
            }
        )

    async def api_start_daily_scan(_request: Request) -> Response:
        async with scan_lock:
            if scan_state["status"] == "running":
                return JSONResponse(
                    {"error": "每日扫描正在运行中，请等待本次完成", "state": scan_state},
                    status_code=409,
                )
            scan_state.update(
                {
                    "status": "running",
                    "started_at": datetime.now(timezone.utc).isoformat(),
                    "finished_at": None,
                    "exit_code": None,
                    "pid": None,
                    "error": None,
                }
            )
            asyncio.create_task(_run_daily_scan_subprocess())
        return JSONResponse({"ok": True, "state": scan_state}, status_code=202)

    async def healthz(_request: Request) -> Response:
        return JSONResponse({"status": "ok"})

    async def login_page(request: Request) -> Response:
        token = request.cookies.get(SESSION_COOKIE_NAME)
        if auth.verify_session_token(token):
            return RedirectResponse(url="/", status_code=302)
        return HTMLResponse(render_login_html())

    async def console_page(_request: Request) -> Response:
        return HTMLResponse(render_console_html())

    async def api_auth_status(request: Request) -> Response:
        token = request.cookies.get(SESSION_COOKIE_NAME)
        return JSONResponse({"authenticated": auth.verify_session_token(token)})

    async def api_auth_login(request: Request) -> Response:
        ip = _client_ip(request)
        limited, retry_after = auth.is_rate_limited(ip)
        if limited:
            return JSONResponse(
                {"error": f"密码错误次数过多，请在 {retry_after} 秒后重试"},
                status_code=429,
            )
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "请求格式无效"}, status_code=400)

        password = str((body or {}).get("password") or "")
        if not auth.verify_password(password, client_ip=ip):
            return JSONResponse({"error": "访问密码不正确"}, status_code=401)

        token = auth.create_session_token()
        resp = JSONResponse({"ok": True})
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=auth.ttl_seconds,
            httponly=True,
            samesite="lax",
            secure=auth.cookie_secure,
            path="/",
        )
        return resp

    async def api_auth_logout(_request: Request) -> Response:
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
        return resp

    # --- 归档浏览与下载 ---
    async def api_archives(_request: Request) -> Response:
        return JSONResponse(_collect_archive_issues(d_dir))

    async def serve_archive_file(request: Request) -> Response:
        filename = request.path_params.get("filename", "")
        target = _resolve_safe_child(d_dir / "archive", filename)
        if target is None:
            return JSONResponse({"error": "归档文件不存在"}, status_code=404)
        return FileResponse(target, media_type="text/html; charset=utf-8")

    async def preview_summary_md(request: Request) -> Response:
        filename = request.path_params.get("filename", "")
        target = _resolve_safe_child(d_dir / "summaries", filename)
        if target is None or target.suffix.lower() != ".md":
            return JSONResponse({"error": "Markdown 文档不存在"}, status_code=404)
        md_text = target.read_text(encoding="utf-8")
        html_doc = render_periodic_html(
            title=target.name,
            markdown_text=md_text,
            period_label=f"完整 AI 总结原文（与微信推送一致）· {target.name}",
        )
        # 在顶部增加一键下载与原文切换工具条
        toolbar = (
            '<div style="display:flex;gap:10px;align-items:center;justify-content:flex-end;margin-bottom:14px;flex-wrap:wrap;">'
            f'<a href="/api/download/file?kind=summary&name={target.name}" '
            'style="padding:5px 12px;border-radius:8px;border:1px solid var(--border);font-size:13px;text-decoration:none;">下载 .md 原文</a>'
            '</div>'
        )
        html_doc = html_doc.replace('<div class="meta-bar">', toolbar + '<div class="meta-bar">', 1)
        return HTMLResponse(html_doc)

    async def api_download_file(request: Request) -> Response:
        kind = request.query_params.get("kind", "")
        name = request.query_params.get("name", "")
        if kind == "archive":
            base = d_dir / "archive"
        elif kind == "summary":
            base = d_dir / "summaries"
        elif kind == "data":
            base = d_dir
        else:
            return JSONResponse({"error": "不支持的下载类型"}, status_code=400)

        target = _resolve_safe_child(base, name)
        if target is None:
            return JSONResponse({"error": "文件不存在"}, status_code=404)
        if target.suffix.lower() not in {".html", ".md", ".jsonl", ".json"}:
            return JSONResponse({"error": "不允许下载该文件类型"}, status_code=403)
        return FileResponse(target, filename=target.name)

    async def api_download_zip(request: Request) -> Response:
        date_str = request.path_params.get("date", "")
        payload = _build_issue_zip(d_dir, date_str)
        if payload is None:
            return JSONResponse({"error": f"未找到 {date_str} 的归档产物"}, status_code=404)
        return Response(
            content=payload,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="horizon-{date_str}.zip"'
            },
        )

    async def api_download_period_zip(request: Request) -> Response:
        period_key = request.path_params.get("period_key", "")
        payload = _build_period_zip(d_dir, period_key)
        if payload is None:
            return JSONResponse({"error": f"未找到周期 {period_key} 的相关文档"}, status_code=404)
        return Response(
            content=payload,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="horizon-{period_key}.zip"'
            },
        )

    async def api_generate_periodic(request: Request) -> Response:
        try:
            body = await request.json()
        except Exception:
            body = {}
        period = str((body or {}).get("period") or "").strip().lower()
        if period not in {"weekly", "monthly"}:
            return JSONResponse({"error": "period 必须为 weekly 或 monthly"}, status_code=400)
        raw_date = (body or {}).get("date")
        try:
            ref_d = date.fromisoformat(str(raw_date)) if raw_date else None
        except ValueError:
            return JSONResponse({"error": "date 格式必须为 YYYY-MM-DD"}, status_code=400)

        try:
            result = await generate_periodic_digest(
                d_dir,
                period,  # type: ignore[arg-type]
                config_path=c_path,
                ref_date=ref_d,
            )
            return JSONResponse({"ok": True, "result": result})
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"error": f"生成周期总结失败：{exc}"}, status_code=502)

    # --- 信息源健康诊断 ---
    async def api_health(_request: Request) -> Response:
        return JSONResponse(summarize_health(d_dir))

    async def api_toggle_source(request: Request) -> Response:
        try:
            body = await request.json()
            key = str((body or {}).get("key") or "").strip()
            enabled = bool((body or {}).get("enabled", False))
            if not key:
                return JSONResponse({"error": "缺少信息源标识 key"}, status_code=400)
            ok, msg = toggle_source_by_health_key(c_path, key, enabled)
            if not ok:
                return JSONResponse({"error": msg}, status_code=404)
            return JSONResponse({"ok": True, "message": msg})
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    # --- 可视化配置中心 ---
    async def api_get_config(_request: Request) -> Response:
        try:
            view = build_config_view(c_path, e_path, root)
            view["trackers"] = load_tracker_config(d_dir)
            return JSONResponse(view)
        except FileNotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        except Exception as exc:
            return JSONResponse({"error": f"读取配置失败：{exc}"}, status_code=500)

    async def api_save_config(request: Request) -> Response:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "请求体必须为合法 JSON"}, status_code=400)

        if not isinstance(body, dict):
            return JSONResponse({"error": "请求体格式无效"}, status_code=400)

        try:
            updated_sections: List[str] = []
            if isinstance(body.get("config"), dict) and body["config"]:
                apply_config_patch(c_path, body["config"])
                updated_sections.append("config.json")

            if isinstance(body.get("trackers"), dict) and body["trackers"]:
                save_tracker_config(d_dir, body["trackers"])
                updated_sections.append("trackers")

            changed_secrets: List[str] = []
            if isinstance(body.get("secrets"), dict) or isinstance(body.get("clear_secrets"), list):
                changed_secrets = update_env_secrets(
                    e_path,
                    body.get("secrets") or {},
                    clear_keys=body.get("clear_secrets") or [],
                )
                if changed_secrets:
                    updated_sections.append(".env")

            view = build_config_view(c_path, e_path, root)
            view["trackers"] = load_tracker_config(d_dir)
            return JSONResponse(
                {
                    "ok": True,
                    "updated": updated_sections,
                    "changed_secrets": changed_secrets,
                    "data": view,
                }
            )
        except Exception as exc:
            return JSONResponse({"error": f"保存失败：{exc}"}, status_code=400)

    # --- Prompt 在线管理 ---
    async def api_list_prompts(_request: Request) -> Response:
        return JSONResponse(
            {
                "items": list_prompts(
                    data_dir=d_dir, config_path=c_path, project_root=root
                )
            }
        )

    async def api_get_prompt(request: Request) -> Response:
        pid = request.query_params.get("id", "")
        try:
            data = read_prompt(pid, data_dir=d_dir, config_path=c_path, project_root=root)
            return JSONResponse(data)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except FileNotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)

    async def api_save_prompt(request: Request) -> Response:
        try:
            body = await request.json()
            pid = str((body or {}).get("id") or "")
            content = (body or {}).get("content")
            data = save_prompt(
                pid,
                content,
                data_dir=d_dir,
                config_path=c_path,
                project_root=root,
            )
            return JSONResponse({"ok": True, "data": data})
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"error": f"保存 Prompt 失败：{exc}"}, status_code=500)

    async def api_restore_prompt(request: Request) -> Response:
        try:
            body = await request.json()
            pid = str((body or {}).get("id") or "")
            data = restore_prompt_backup(
                pid, data_dir=d_dir, config_path=c_path, project_root=root
            )
            return JSONResponse({"ok": True, "data": data})
        except (ValueError, FileNotFoundError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    # --- 独立追踪器（GitHub / Product Hunt / Starter Story Top N）---
    async def api_get_tracker(request: Request) -> Response:
        name = request.path_params.get("name", "").strip().lower()
        cfg_key_map = {
            "github": "github",
            "starter-story": "starter_story",
            "product-hunt": "product_hunt",
        }
        if name not in cfg_key_map:
            return JSONResponse({"error": f"不支持的追踪器：{name}"}, status_code=404)
        cfg = load_tracker_config(d_dir)[cfg_key_map[name]]
        snap = load_snapshot(d_dir, name)
        return JSONResponse({"tracker": name, "config": cfg, "snapshot": snap})

    async def api_scan_tracker(request: Request) -> Response:
        name = request.path_params.get("name", "").strip().lower()
        if name not in {"github", "starter-story", "product-hunt"}:
            return JSONResponse({"error": f"不支持的追踪器：{name}"}, status_code=404)

        proxy = _get_configured_proxy(c_path)
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}

        try:
            if name == "github":
                snap = await run_github_tracker(
                    d_dir,
                    top_n=body.get("top_n"),
                    since=body.get("since"),
                    language=body.get("language"),
                    proxy=proxy,
                )
            elif name == "product-hunt":
                snap = await run_product_hunt_tracker(
                    d_dir,
                    top_n=body.get("top_n"),
                    proxy=proxy,
                )
            else:
                snap = await run_starter_story_tracker(
                    d_dir,
                    top_n=body.get("top_n"),
                    proxy=proxy,
                )
            return JSONResponse({"ok": True, "snapshot": snap})
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=502)

    routes = [
        Route("/healthz", healthz, methods=["GET"]),
        Route("/login", login_page, methods=["GET"]),
        Route("/", console_page, methods=["GET"]),
        Route("/api/auth/status", api_auth_status, methods=["GET"]),
        Route("/api/auth/login", api_auth_login, methods=["POST"]),
        Route("/api/auth/logout", api_auth_logout, methods=["POST"]),
        Route("/api/archives", api_archives, methods=["GET"]),
        Route("/archive/{filename:path}", serve_archive_file, methods=["GET"]),
        Route("/preview/md/{filename:path}", preview_summary_md, methods=["GET"]),
        Route("/api/download/file", api_download_file, methods=["GET"]),
        Route("/api/download/zip/{date:str}", api_download_zip, methods=["GET"]),
        Route("/api/download/period-zip/{period_key:str}", api_download_period_zip, methods=["GET"]),
        Route("/api/periodic/generate", api_generate_periodic, methods=["POST"]),
        Route("/api/health", api_health, methods=["GET"]),
        Route("/api/health/toggle-source", api_toggle_source, methods=["POST"]),
        Route("/api/config", api_get_config, methods=["GET"]),
        Route("/api/config", api_save_config, methods=["POST"]),
        Route("/api/prompts", api_list_prompts, methods=["GET"]),
        Route("/api/prompts/item", api_get_prompt, methods=["GET"]),
        Route("/api/prompts/save", api_save_prompt, methods=["POST"]),
        Route("/api/prompts/restore", api_restore_prompt, methods=["POST"]),
        Route("/api/scan/daily", api_start_daily_scan, methods=["POST"]),
        Route("/api/scan/daily/status", api_daily_scan_status, methods=["GET"]),
        Route("/api/trackers/{name:str}", api_get_tracker, methods=["GET"]),
        Route("/api/trackers/{name:str}/scan", api_scan_tracker, methods=["POST"]),
    ]

    app = Starlette(routes=routes)
    app.add_middleware(AuthMiddleware)
    return app


def main(argv: Optional[List[str]] = None) -> int:
    """horizon-web 命令行启动入口。"""
    parser = argparse.ArgumentParser(description="启动 Horizon 家庭服务器 Web 控制台")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址（默认 0.0.0.0）")
    parser.add_argument("--port", type=int, default=8080, help="监听端口（默认 8080）")
    parser.add_argument("--data-dir", type=Path, default=None, help="数据目录（默认 ./data）")
    parser.add_argument("--config", type=Path, default=None, help="配置文件路径（默认 data/config.json）")
    parser.add_argument("--env-file", type=Path, default=None, help=".env 路径（默认 ./.env）")
    args = parser.parse_args(argv)

    try:
        app = create_app(
            data_dir=args.data_dir,
            config_path=args.config,
            env_path=args.env_file,
        )
    except WebAuthNotConfiguredError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
