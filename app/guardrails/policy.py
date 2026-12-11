"""Tool permission whitelist/blacklist and per-user rate limit & daily token budget circuit breaker."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class ToolPolicy:
    """Enforces allowed/denied tool lists before execution."""

    allowed_tools: set[str] | None = None
    denied_tools: set[str] = field(default_factory=set)

    def is_allowed(self, tool_name: str) -> bool:
        if tool_name in self.denied_tools:
            return False
        if self.allowed_tools is not None:
            return tool_name in self.allowed_tools
        return True

    def filter_names(self, names: list[str]) -> list[str]:
        return [n for n in names if self.is_allowed(n)]


@dataclass
class QuotaStatus:
    allowed: bool
    reason: str | None = None
    rpm_used: int = 0
    rpm_limit: int = 0
    tokens_used_today: int = 0
    daily_token_limit: int = 0


class QuotaLimiter:
    """Per-user RPM rate limiter + daily token budget circuit breaker (Redis or in-memory)."""

    def __init__(
        self,
        *,
        rpm_limit: int = 20,
        daily_token_limit: int = 200_000,
        redis_url: str = "",
        prefix: str = "careerpilot:quota:",
    ):
        self.rpm_limit = rpm_limit
        self.daily_token_limit = daily_token_limit
        self.prefix = prefix
        self._redis: Any = None
        if redis_url:
            try:
                import redis

                client = redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=2)
                client.ping()
                self._redis = client
            except Exception:  # noqa: BLE001
                self._redis = None
        # In-memory fallback stores
        self._mem_rpm: dict[str, list[float]] = {}
        self._mem_tokens: dict[tuple[str, str], int] = {}

    @property
    def backend(self) -> str:
        return "redis" if self._redis is not None else "memory"

    @staticmethod
    def _today() -> str:
        return datetime.now(UTC).strftime("%Y-%m-%d")

    def check_and_consume_request(self, user_id: str) -> QuotaStatus:
        """Check daily token budget and consume 1 request slot in the current 60s window."""
        tokens_today = self.get_daily_tokens(user_id)
        if self.daily_token_limit > 0 and tokens_today >= self.daily_token_limit:
            return QuotaStatus(
                allowed=False,
                reason=f"已达到今日 Token 预算上限（{tokens_today:,}/{self.daily_token_limit:,}），明日自动重置。",
                rpm_used=0,
                rpm_limit=self.rpm_limit,
                tokens_used_today=tokens_today,
                daily_token_limit=self.daily_token_limit,
            )

        if self._redis is not None:
            minute_bucket = int(time.time() // 60)
            key = f"{self.prefix}rpm:{user_id}:{minute_bucket}"
            used = int(self._redis.incr(key))
            if used == 1:
                self._redis.expire(key, 90)
        else:
            now = time.monotonic()
            window = [t for t in self._mem_rpm.get(user_id, []) if now - t < 60.0]
            if self.rpm_limit > 0 and len(window) >= self.rpm_limit:
                self._mem_rpm[user_id] = window
                return QuotaStatus(
                    allowed=False,
                    reason=f"请求过于频繁（上限 {self.rpm_limit} 次/分钟），请稍后再试。",
                    rpm_used=len(window),
                    rpm_limit=self.rpm_limit,
                    tokens_used_today=tokens_today,
                    daily_token_limit=self.daily_token_limit,
                )
            window.append(now)
            self._mem_rpm[user_id] = window
            used = len(window)

        if self.rpm_limit > 0 and used > self.rpm_limit:
            return QuotaStatus(
                allowed=False,
                reason=f"请求过于频繁（上限 {self.rpm_limit} 次/分钟），请稍后再试。",
                rpm_used=used,
                rpm_limit=self.rpm_limit,
                tokens_used_today=tokens_today,
                daily_token_limit=self.daily_token_limit,
            )
        return QuotaStatus(
            allowed=True,
            rpm_used=used,
            rpm_limit=self.rpm_limit,
            tokens_used_today=tokens_today,
            daily_token_limit=self.daily_token_limit,
        )

    def record_tokens(self, user_id: str, total_tokens: int) -> int:
        if total_tokens <= 0:
            return self.get_daily_tokens(user_id)
        today = self._today()
        if self._redis is not None:
            key = f"{self.prefix}tokens:{user_id}:{today}"
            used = int(self._redis.incrby(key, total_tokens))
            if used == total_tokens:
                self._redis.expire(key, 86400 * 2)
            return used
        k = (user_id, today)
        self._mem_tokens[k] = self._mem_tokens.get(k, 0) + total_tokens
        return self._mem_tokens[k]

    def get_daily_tokens(self, user_id: str) -> int:
        today = self._today()
        if self._redis is not None:
            raw = self._redis.get(f"{self.prefix}tokens:{user_id}:{today}")
            return int(raw) if raw else 0
        return self._mem_tokens.get((user_id, today), 0)

    def summary(self, user_id: str = "default") -> dict[str, Any]:
        return {
            "backend": self.backend,
            "rpm_limit": self.rpm_limit,
            "daily_token_limit": self.daily_token_limit,
            "tokens_used_today": self.get_daily_tokens(user_id),
        }
