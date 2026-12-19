#!/usr/bin/env bash
# Horizon 家庭服务器一键更新脚本（兼容 Docker Compose 与裸机 uv/systemd 部署）
# 用法：
#   ./scripts/update_server.sh                # 自动检测部署方式并更新 my-horizon
#   ./scripts/update_server.sh --mode docker  # 强制 Docker Compose 模式
#   ./scripts/update_server.sh --mode native  # 强制裸机 uv/systemd 模式

set -euo pipefail

BRANCH="my-horizon"
MODE="auto"
PORT="8080"
SERVICE_NAME="horizon-web"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --branch)
      BRANCH="$2"
      shift 2
      ;;
    --mode)
      MODE="$2"
      shift 2
      ;;
    --port)
      PORT="$2"
      shift 2
      ;;
    --service)
      SERVICE_NAME="$2"
      shift 2
      ;;
    *)
      echo "[ERROR] 未知参数: $1" >&2
      exit 2
      ;;
  esac
done

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

echo "==> [1/4] 检查工作区与拉取分支: origin/${BRANCH}"
STASHED_PROFILES=0
DIRTY_FILES="$(git status --porcelain --untracked-files=no)"
if [[ -n "$DIRTY_FILES" ]]; then
  NON_PROFILE_DIRTY="$(echo "$DIRTY_FILES" | grep -vE '^[[:space:]]*[MADRCU]+[[:space:]]+profiles/' || true)"
  if [[ -n "$NON_PROFILE_DIRTY" ]]; then
    echo "[ERROR] 检测到未提交的源码改动，请先处理（git status / git stash）后再更新。" >&2
    exit 1
  fi
  echo "[INFO] 检测到网页端自定义修改了 profiles/，更新期间将临时暂存并在更新后自动恢复。"
  git stash push -m "horizon-web-profiles-auto" -- profiles/ >/dev/null
  STASHED_PROFILES=1
fi

git fetch origin "$BRANCH"
CURRENT_BRANCH="$(git rev-parse --abbrev-ref HEAD)"
if [[ "$CURRENT_BRANCH" != "$BRANCH" ]]; then
  git checkout -B "$BRANCH" "origin/${BRANCH}"
else
  git pull --ff-only origin "$BRANCH"
fi

if [[ "$STASHED_PROFILES" -eq 1 ]]; then
  git stash pop >/dev/null || echo "[WARN] 恢复自定义 profiles/ 时存在冲突，请执行 git status 检查。" >&2
fi

echo "==> [2/4] 检查 .env 配置"
if [[ ! -f ".env" ]]; then
  echo "[WARN] 未找到 .env 文件，请参考 .env.example 创建后再启动服务。" >&2
elif ! grep -Eq '^[[:space:]]*HORIZON_WEB_PASSWORD[[:space:]]*=[[:space:]]*[^[:space:]]+' .env; then
  echo "[WARN] .env 中尚未设置 HORIZON_WEB_PASSWORD，Web 控制台将拒绝启动。" >&2
  echo "       可执行: echo 'HORIZON_WEB_PASSWORD=你的强密码' >> .env" >&2
fi

if [[ "$MODE" == "auto" ]]; then
  if command -v systemctl >/dev/null 2>&1 && systemctl --user list-unit-files "${SERVICE_NAME}.service" 2>/dev/null | grep -q "${SERVICE_NAME}.service"; then
    MODE="native"
  elif command -v docker >/dev/null 2>&1 && docker compose ps -q horizon-web >/dev/null 2>&1 && [[ -n "$(docker compose ps -q horizon-web 2>/dev/null)" ]]; then
    MODE="docker"
  elif command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files "${SERVICE_NAME}.service" 2>/dev/null | grep -q "${SERVICE_NAME}.service"; then
    MODE="native"
  elif command -v docker >/dev/null 2>&1 && [[ -f "docker-compose.yml" ]]; then
    MODE="docker"
  else
    MODE="native"
  fi
fi

echo "==> [3/4] 按 [${MODE}] 模式更新依赖并重启服务"
if [[ "$MODE" == "docker" ]]; then
  docker compose build
  docker compose up -d horizon-web
elif [[ "$MODE" == "native" ]]; then
  UV_BIN="$(command -v uv || true)"
  if [[ -z "$UV_BIN" && -x "${HOME}/.local/bin/uv" ]]; then
    UV_BIN="${HOME}/.local/bin/uv"
  fi
  if [[ -n "$UV_BIN" ]]; then
    "$UV_BIN" sync --frozen --no-dev
  elif [[ -x ".venv/bin/pip" ]]; then
    .venv/bin/pip install -e .
  fi

  if command -v systemctl >/dev/null 2>&1 && systemctl --user is-enabled "${SERVICE_NAME}" >/dev/null 2>&1; then
    systemctl --user restart "${SERVICE_NAME}"
  elif command -v systemctl >/dev/null 2>&1 && systemctl is-enabled "${SERVICE_NAME}" >/dev/null 2>&1; then
    sudo systemctl restart "${SERVICE_NAME}"
  else
    echo "[INFO] 未检测到已启用的 systemd 服务 ${SERVICE_NAME}，请手动重启:"
    echo "       .venv/bin/horizon-web --host 0.0.0.0 --port ${PORT}"
  fi
else
  echo "[ERROR] 不支持的模式: ${MODE}（仅支持 auto | docker | native）" >&2
  exit 2
fi

echo "==> [4/4] 健康检查 (http://127.0.0.1:${PORT}/healthz)"
if command -v curl >/dev/null 2>&1; then
  for i in 1 2 3 4 5; do
    if curl -fsS "http://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then
      echo "[OK] Horizon Web 控制台已就绪：http://$(hostname -I 2>/dev/null | awk '{print $1}' || echo '127.0.0.1'):${PORT}"
      exit 0
    fi
    sleep 1
  done
  echo "[WARN] 健康检查未在 5 秒内响应，请查看日志排查（docker compose logs horizon-web 或 journalctl -u ${SERVICE_NAME}）。" >&2
else
  echo "[OK] 更新完成（未安装 curl，已跳过 /healthz 检查）。"
fi
