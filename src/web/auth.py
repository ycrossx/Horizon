"""Web 控制台强制密码鉴权与签名 Session Cookie 模块。

安全设计：
- 强制要求配置 ``HORIZON_WEB_PASSWORD``，未配置时拒绝启动（禁止无密码裸奔）。
- 使用 ``hmac.compare_digest`` 进行常量时间密码校验。
- 使用 HMAC-SHA256 签名 Session Token 存入 ``HttpOnly; SameSite=Lax`` Cookie。
- 内置基于客户端 IP 的简单登录失败速率限制。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from typing import Dict, List, Optional, Tuple


SESSION_COOKIE_NAME = "horizon_session"
DEFAULT_SESSION_TTL_SECONDS = 7 * 24 * 3600  # 7 天
MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_SECONDS = 60


class WebAuthNotConfiguredError(RuntimeError):
    """未配置 HORIZON_WEB_PASSWORD 时抛出，阻止服务以无保护状态启动。"""


class WebAuthManager:
    """管理密码验证、签名 Session 签发/校验与登录限流。"""

    def __init__(
        self,
        password: str,
        *,
        secret: Optional[str] = None,
        ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS,
        cookie_secure: bool = False,
    ) -> None:
        cleaned = (password or "").strip()
        if not cleaned:
            raise WebAuthNotConfiguredError(
                "未配置 HORIZON_WEB_PASSWORD。为保护家庭服务器配置与 API Key，"
                "请在 .env 或环境变量中设置 HORIZON_WEB_PASSWORD 后再启动 Web 控制台。"
            )
        self._password = cleaned
        self.ttl_seconds = max(300, int(ttl_seconds))
        self.cookie_secure = bool(cookie_secure)

        # 基于密码（及可选独立 secret）派生签名密钥：修改密码后旧 Session 自动全部失效
        key_material = f"horizon-web-v1:{secret or ''}:{cleaned}".encode("utf-8")
        self._signing_key = hashlib.sha256(key_material).digest()

        # 简易内存限流：ip -> (失败时间戳列表)
        self._failed_attempts: Dict[str, List[float]] = {}

    @classmethod
    def from_env(cls) -> "WebAuthManager":
        password = os.getenv("HORIZON_WEB_PASSWORD", "")
        secret = os.getenv("HORIZON_WEB_SECRET")
        secure_flag = os.getenv("HORIZON_WEB_COOKIE_SECURE", "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        return cls(password=password, secret=secret, cookie_secure=secure_flag)

    def is_rate_limited(self, client_ip: str, *, now: Optional[float] = None) -> Tuple[bool, int]:
        """检查该客户端 IP 是否处于登录失败冷却期，返回 (是否受限, 剩余秒数)。"""
        now_ts = time.time() if now is None else now
        attempts = [
            ts for ts in self._failed_attempts.get(client_ip, []) if now_ts - ts < LOCKOUT_SECONDS
        ]
        if attempts:
            self._failed_attempts[client_ip] = attempts
        else:
            self._failed_attempts.pop(client_ip, None)

        if len(attempts) >= MAX_LOGIN_ATTEMPTS:
            retry_after = max(1, int(LOCKOUT_SECONDS - (now_ts - attempts[0])))
            return True, retry_after
        return False, 0

    def verify_password(
        self,
        candidate: str,
        *,
        client_ip: str = "local",
        now: Optional[float] = None,
    ) -> bool:
        """校验登录密码并维护失败限流状态。"""
        now_ts = time.time() if now is None else now
        limited, _ = self.is_rate_limited(client_ip, now=now_ts)
        if limited:
            return False

        matched = hmac.compare_digest(
            (candidate or "").encode("utf-8"),
            self._password.encode("utf-8"),
        )
        if matched:
            self._failed_attempts.pop(client_ip, None)
            return True

        self._failed_attempts.setdefault(client_ip, []).append(now_ts)
        return False

    def create_session_token(self, *, now: Optional[float] = None) -> str:
        """签发带过期时间与随机 nonce 的 HMAC-SHA256 Session Token。"""
        now_ts = int(time.time() if now is None else now)
        exp_ts = now_ts + self.ttl_seconds
        nonce = secrets.token_hex(12)
        payload = f"{exp_ts}:{nonce}"
        sig = hmac.new(
            self._signing_key, payload.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return f"{payload}.{sig}"

    def verify_session_token(self, token: Optional[str], *, now: Optional[float] = None) -> bool:
        """验证 Session Token 签名及有效期。"""
        if not token or "." not in token:
            return False
        payload, sig = token.rsplit(".", 1)
        if ":" not in payload or not sig:
            return False

        expected_sig = hmac.new(
            self._signing_key, payload.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return False

        exp_str, _ = payload.split(":", 1)
        try:
            exp_ts = int(exp_str)
        except ValueError:
            return False

        now_ts = int(time.time() if now is None else now)
        return now_ts < exp_ts
