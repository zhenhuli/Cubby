"""登录失败限流：同一来源 IP 60 秒内失败 5 次后返回 RATE_LIMITED（docs/03 §6.6）。

每次登录尝试先在锁内占位，避免并发请求在记录失败前同时绕过阈值：
失败保留占位，成功清空该 IP 的全部记录，请求非法或内部异常时释放本次占位。
"""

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
        self._attempts: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _prune_locked(self, key: str, now: float) -> list[float]:
        cutoff = now - self._window_seconds
        recent = [stamp for stamp in self._attempts.get(key, []) if stamp > cutoff]
        if recent:
            self._attempts[key] = recent
        else:
            self._attempts.pop(key, None)
        return recent

    def _rate_limited(self, recent: list[float], now: float) -> CubbyError:
        retry_after = max(1, math.ceil(min(recent) + self._window_seconds - now))
        return CubbyError(
            "RATE_LIMITED",
            "登录失败次数过多，请稍后重试",
            hint=f"等待 {retry_after} 秒后重试",
            details={"retry_after": retry_after},
        )

    def begin_attempt(self, ip: str, now: float) -> None:
        """在锁内检查并先占用一次尝试名额；达到阈值时抛 RATE_LIMITED。"""
        with self._lock:
            recent = self._prune_locked(ip, now)
            if len(recent) >= self._max_failures:
                raise self._rate_limited(recent, now)
            recent.append(now)
            self._attempts[ip] = recent

    def release_attempt(self, ip: str, now: float) -> None:
        """撤销本次尚未形成登录结果的占位（请求非法或内部异常时调用）。"""
        with self._lock:
            recent = self._prune_locked(ip, now)
            if now in recent:
                recent.remove(now)
            if recent:
                self._attempts[ip] = recent
            else:
                self._attempts.pop(ip, None)

    def record_success(self, ip: str) -> None:
        """成功登录清零该 IP 的失败与占位记录。"""
        with self._lock:
            self._attempts.pop(ip, None)
