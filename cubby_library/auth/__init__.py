"""鉴权层：多令牌、内置主人令牌、Cookie 会话、权限判定与 8766 签名令牌。"""

from __future__ import annotations

from cubby_library.auth.authenticator import RequestCredentials, resolve_principal
from cubby_library.auth.file_tokens import (
    FILE_TOKEN_TTL_SECONDS,
    FileToken,
    JtiRegistry,
    compute_upload_max_bytes,
    issue_file_token,
    token_unauthorized,
    verify_file_token,
)
from cubby_library.auth.keys import (
    cookie_signing_key,
    file_signing_key,
    load_or_create_secret,
    session_secret_path,
)
from cubby_library.auth.principal import (
    HOST_ACTOR,
    Permission,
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
from cubby_library.auth.session import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    SessionToken,
    decode_session_cookie,
    issue_session_cookie,
)
from cubby_library.auth.tokens import (
    RESERVED_TOKEN_NAME,
    TOKEN_PREFIX,
    TokenPatch,
    TokenService,
    generate_secret,
    generate_token_id,
    is_valid_secret_format,
)

__all__ = [
    "FILE_TOKEN_TTL_SECONDS",
    "HOST_ACTOR",
    "RESERVED_TOKEN_NAME",
    "SESSION_COOKIE_NAME",
    "SESSION_TTL_SECONDS",
    "TOKEN_PREFIX",
    "FileToken",
    "JtiRegistry",
    "LoginRateLimiter",
    "Permission",
    "Principal",
    "RequestCredentials",
    "SessionToken",
    "TokenPatch",
    "TokenService",
    "can_edit_asset",
    "compute_upload_max_bytes",
    "cookie_signing_key",
    "decode_session_cookie",
    "file_signing_key",
    "generate_secret",
    "generate_token_id",
    "host_principal",
    "is_loopback_host",
    "is_valid_secret_format",
    "issue_file_token",
    "issue_session_cookie",
    "load_or_create_secret",
    "require_asset_owner",
    "require_host",
    "require_write",
    "resolve_principal",
    "session_secret_path",
    "token_principal",
    "token_unauthorized",
    "verify_file_token",
]
