"""认证主体、回环地址判定与权限矩阵（docs/03 §6、docs/06 §3）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, cast

from cubby_library.errors import CubbyError
from cubby_library.storage.tokens import TokenRecord

HOST_ACTOR = "本机"
Permission = Literal["read", "write"]
PrincipalKind = Literal["host", "token"]
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})


@dataclass(frozen=True)
class Principal:
    """一次请求的认证主体：持有内置主人令牌的主机主人，或持有有效令牌的调用方。"""

    kind: PrincipalKind
    name: str
    permission: Permission
    token_id: str | None = None

    @property
    def is_host(self) -> bool:
        return self.kind == "host"

    @property
    def actor(self) -> str:
        """审计与 owner 使用的操作者名称。"""
        return HOST_ACTOR if self.is_host else self.name


def host_principal() -> Principal:
    return Principal(kind="host", name=HOST_ACTOR, permission="write", token_id=None)


def token_principal(record: TokenRecord) -> Principal:
    """按令牌记录解析主体；内置「本机」主人令牌映射为主人体。"""
    if record.is_host:
        return Principal(kind="host", name=HOST_ACTOR, permission="write", token_id=record.token_id)
    return Principal(
        kind="token",
        name=record.name,
        permission=cast(Permission, record.permission),
        token_id=record.token_id,
    )


def is_loopback_host(host: str | None) -> bool:
    """判断请求来源是否为本机回环地址（含 IPv6 映射形式与方括号写法）。"""
    if not host:
        return False
    cleaned = host.strip().lower()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    return cleaned in _LOOPBACK_HOSTS


def require_write(principal: Principal) -> None:
    """写操作要求读写权限（主人或 write 令牌）。"""
    if principal.permission != "write":
        raise CubbyError(
            "FORBIDDEN",
            "只读令牌不能执行写操作",
            hint="使用读写令牌或由主机主人操作",
            details={"reason": "read_only"},
        )


def require_host(principal: Principal) -> None:
    """仅主机主人（持有内置主人令牌）可执行的管理操作。"""
    if not principal.is_host:
        raise CubbyError(
            "FORBIDDEN",
            "仅主机主人可执行此操作",
            hint="使用本机桌面窗口，或携带本机主人令牌访问",
            details={"reason": "host_only"},
        )


def can_edit_asset(principal: Principal, owner: str) -> bool:
    """是否可修改/归档/恢复指定 owner 的资产。"""
    if principal.is_host:
        return True
    return principal.permission == "write" and principal.name == owner


def require_asset_owner(principal: Principal, owner: str) -> None:
    """写权限令牌只能修改自己创建的资产；主人不受限；越权带 not_owner。"""
    require_write(principal)
    if can_edit_asset(principal, owner):
        return
    raise CubbyError(
        "FORBIDDEN",
        "只能修改自己创建的资产",
        hint="使用创建该资产的读写令牌或由主机主人操作",
        details={"reason": "not_owner"},
    )
