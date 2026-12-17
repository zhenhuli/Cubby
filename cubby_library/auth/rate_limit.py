"""登录失败限流：同一来源 IP 60 秒内失败 5 次后返回 RATE_LIMITED（docs/03 §6.6）。"""

from __future__ import annotations

import math
import threading

from cubby_library.errors import CubbyError


class LoginRateLimiter:
    """进程内滑动窗口限流器；时间由调用方传入，便于测试与统一时钟。"""

    def __init__(self, *, max_failures: int = 5, window_seconds: int = 60) -> None:
        if max_failures < 1 or window_seconds < 1:
            raise CubbyError("INVALID_ARGUMENT", "限流参数必须为正整数")
        self._max_failures = max_failures
        self._window_seconds = window_seconds
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _prune_locked(self, key: str, now: float) -> list[float]:
        cutoff = now - self._window_seconds
        recent = [stamp for stamp in self._failures.get(key, []) if stamp > cutoff]
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
        return recent

    def check_allowed(self, ip: str, now: float) -> None:
        """失败次数已达到阈值时抛出 RATE_LIMITED（details 含 retry_after 秒数）。"""
        with self._lock:
            recent = self._prune_locked(ip, now)
            if len(recent) < self._max_failures:
                return
            retry_after = max(1, math.ceil(recent[0] + self._window_seconds - now))
        raise CubbyError(
            "RATE_LIMITED",
            "登录失败次数过多，请稍后重试",
            hint=f"等待 {retry_after} 秒后重试",
            details={"retry_after": retry_after},
        )

    def record_failure(self, ip: str, now: float) -> None:
        with self._lock:
            recent = self._prune_locked(ip, now)
            recent.append(now)
            self._failures[ip] = recent

    def record_success(self, ip: str) -> None:
        """成功登录清零该 IP 的失败记录。"""
        with self._lock:
            self._failures.pop(ip, None)
