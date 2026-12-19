from __future__ import annotations

import threading

import pytest

from cubby_library.auth.principal import (
    HOST_ACTOR,
    Principal,
    can_edit_asset,
    host_principal,
    is_loopback_host,
    require_asset_owner,
    require_host,
    require_write,
    token_principal,
)
from cubby_library.auth.rate_limit import LoginRateLimiter
from cubby_library.errors import CubbyError
from cubby_library.storage.tokens import TokenRecord


def _record(name: str, permission: str, enabled: bool = True, *, is_host: bool = False) -> TokenRecord:
    return TokenRecord(
        token_id="tok_0123456789ab",
        name=name,
        secret="cb_" + "a" * 43,
        permission=permission,
        enabled=enabled,
        created_at="2026-12-17T00:00:00Z",
        updated_at="2026-12-17T00:00:00Z",
        last_used_at=None,
        is_host=is_host,
    )


def test_is_loopback_host_variants() -> None:
    for host in ("127.0.0.1", "::1", "[::1]", "::ffff:127.0.0.1", " 127.0.0.1 "):
        assert is_loopback_host(host) is True
    for host in (None, "", "192.168.1.2", "10.0.0.1", "localhost", "127.0.0.2"):
        assert is_loopback_host(host) is False


def test_principals_properties() -> None:
    host = host_principal()
    assert host.is_host is True
    assert host.actor == HOST_ACTOR
    assert host.permission == "write"
    assert host.token_id is None
    read_token = token_principal(_record("只读", "read"))
    assert read_token.is_host is False
    assert read_token.actor == "只读"
    assert read_token.permission == "read"
    assert read_token.token_id == "tok_0123456789ab"
    write_token = token_principal(_record("读写", "write"))
    assert write_token.permission == "write"
    host_token = token_principal(_record(HOST_ACTOR, "write", is_host=True))
    assert host_token.is_host is True
    assert host_token.actor == HOST_ACTOR
    assert host_token.permission == "write"
    assert host_token.token_id == "tok_0123456789ab"


def test_require_write_matrix() -> None:
    require_write(host_principal())
    require_write(token_principal(_record("读写", "write")))
    with pytest.raises(CubbyError) as excinfo:
        require_write(token_principal(_record("只读", "read")))
    assert excinfo.value.code == "FORBIDDEN"
    assert excinfo.value.status == 403
    assert excinfo.value.details["reason"] == "read_only"


def test_require_host_matrix() -> None:
    require_host(host_principal())
    for permission in ("read", "write"):
        with pytest.raises(CubbyError) as excinfo:
            require_host(token_principal(_record("同事", permission)))
        assert excinfo.value.code == "FORBIDDEN"
        assert excinfo.value.details["reason"] == "host_only"


def test_can_edit_and_require_asset_owner_matrix() -> None:
    host = host_principal()
    writer = token_principal(_record("编辑甲", "write"))
    reader = token_principal(_record("编辑乙", "read"))
    assert can_edit_asset(host, "任何人") is True
    assert can_edit_asset(writer, "编辑甲") is True
    assert can_edit_asset(writer, "他人") is False
    assert can_edit_asset(reader, "编辑乙") is False
    assert can_edit_asset(reader, "他人") is False

    require_asset_owner(host, "任意")
    require_asset_owner(writer, "编辑甲")
    with pytest.raises(CubbyError) as excinfo:
        require_asset_owner(writer, "他人")
    assert excinfo.value.code == "FORBIDDEN"
    assert excinfo.value.details["reason"] == "not_owner"
    with pytest.raises(CubbyError) as excinfo:
        require_asset_owner(reader, "编辑乙")
    assert excinfo.value.code == "FORBIDDEN"
    assert excinfo.value.details["reason"] == "read_only"
    with pytest.raises(CubbyError) as excinfo:
        require_asset_owner(Principal(kind="token", name="未知", permission="read"), "未知")
    assert excinfo.value.code == "FORBIDDEN"


def test_rate_limiter_blocks_after_five_failures_and_expires() -> None:
    limiter = LoginRateLimiter()
    for offset in range(4):
        limiter.begin_attempt("10.0.0.5", 1000 + offset)
    limiter.begin_attempt("10.0.0.5", 1004.5)
    with pytest.raises(CubbyError) as excinfo:
        limiter.begin_attempt("10.0.0.5", 1005)
    assert excinfo.value.code == "RATE_LIMITED"
    assert excinfo.value.status == 429
    assert excinfo.value.details["retry_after"] == 55
    assert "55" in excinfo.value.hint
    # 其他 IP 不受影响
    limiter.begin_attempt("10.0.0.6", 1005)
    # 时间窗口滑过后允许重试（最早失败在 1000，窗口 60 秒）
    limiter.begin_attempt("10.0.0.5", 1060)
    limiter.begin_attempt("10.0.0.5", 2000)


def test_rate_limiter_success_resets_and_partial_window() -> None:
    limiter = LoginRateLimiter()
    for offset in range(4):
        limiter.begin_attempt("ip", 100 + offset)
    limiter.record_success("ip")
    for offset in range(4):
        limiter.begin_attempt("ip", 105 + offset)
    limiter.begin_attempt("ip", 109)
    with pytest.raises(CubbyError) as excinfo:
        limiter.begin_attempt("ip", 109)
    assert excinfo.value.details["retry_after"] == 56

    # 窗口部分过期后剩余失败次数不足 5 次
    for minute in range(5):
        limiter.begin_attempt("ip2", 1000 + minute)
    with pytest.raises(CubbyError) as excinfo:
        limiter.begin_attempt("ip2", 1059)
    assert excinfo.value.details["retry_after"] == 1
    limiter.begin_attempt("ip2", 1061)


def test_rate_limiter_release_attempt_returns_slot_and_expires() -> None:
    limiter = LoginRateLimiter(max_failures=2, window_seconds=60)
    limiter.begin_attempt("ip", 10)
    limiter.begin_attempt("ip", 11)
    with pytest.raises(CubbyError):
        limiter.begin_attempt("ip", 12)
    limiter.release_attempt("ip", 11)
    limiter.begin_attempt("ip", 13)
    with pytest.raises(CubbyError):
        limiter.begin_attempt("ip", 14)
    # 成功清零后，迟到的异常释放与旧占位都不再生效
    limiter.record_success("ip")
    limiter.release_attempt("ip", 10)
    limiter.begin_attempt("ip", 15)
    limiter.begin_attempt("ip", 16)
    with pytest.raises(CubbyError):
        limiter.begin_attempt("ip", 17)
    # 窗口滑过后旧占位自动过期
    limiter.begin_attempt("ip", 76)
    limiter.begin_attempt("ip", 77)


def test_rate_limiter_concurrent_attempts_cannot_exceed_limit() -> None:
    limiter = LoginRateLimiter(max_failures=5, window_seconds=60)
    worker_count = 32
    barrier = threading.Barrier(worker_count)
    results: list[str] = []
    results_lock = threading.Lock()

    def attempt() -> None:
        barrier.wait()
        try:
            limiter.begin_attempt("10.0.0.9", 1000)
        except CubbyError as exc:
            outcome = exc.code
        else:
            outcome = "allowed"
        with results_lock:
            results.append(outcome)

    threads = [threading.Thread(target=attempt) for _ in range(worker_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert sorted(results) == ["RATE_LIMITED"] * (worker_count - 5) + ["allowed"] * 5


def test_rate_limiter_non_monotonic_clock_uses_earliest_attempt() -> None:
    limiter = LoginRateLimiter(max_failures=2, window_seconds=60)
    limiter.begin_attempt("ip", 20)
    limiter.begin_attempt("ip", 10)
    with pytest.raises(CubbyError) as excinfo:
        limiter.begin_attempt("ip", 21)
    assert excinfo.value.details["retry_after"] == 49


def test_rate_limiter_validates_params() -> None:
    with pytest.raises(CubbyError) as excinfo:
        LoginRateLimiter(max_failures=0)
    assert excinfo.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CubbyError):
        LoginRateLimiter(window_seconds=0)
