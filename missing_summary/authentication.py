from __future__ import annotations

"""认证提供者边界。

当前版本只启用本地账号认证。本模块提前固定企业 OIDC 对接需要的
身份字段和提供者接口，避免未来接入时重写现有会话、角色与审计逻辑。
不含网络请求、公司地址、Client ID、密钥或令牌处理。
"""

from dataclasses import dataclass
from typing import Any, Callable, Protocol


LOCAL_AUTH_PROVIDER = "local"
OIDC_AUTH_PROVIDER = "oidc"
IDENTITY_FIELDS = (
    "issuer",
    "subject",
    "username",
    "display_name",
    "employee_id",
    "group_ids",
)


@dataclass(frozen=True)
class EnterpriseAuthConfig:
    """未来企业认证的非敏感配置约定；当前固定为未启用。"""

    enabled: bool = False
    provider: str = OIDC_AUTH_PROVIDER
    issuer: str = ""
    client_id: str = ""
    redirect_uri: str = ""
    scopes: tuple[str, ...] = ("openid", "profile")
    subject_claim: str = "sub"
    username_claim: str = "preferred_username"
    display_name_claim: str = "name"
    employee_id_claim: str = "employee_id"
    groups_claim: str = "groups"


DEFAULT_ENTERPRISE_AUTH_CONFIG = EnterpriseAuthConfig()


@dataclass(frozen=True)
class ExternalIdentity:
    """企业认证完成后可映射到本地用户的身份载体。"""

    issuer: str
    subject: str
    username: str
    display_name: str
    employee_id: str = ""
    group_ids: tuple[str, ...] = ()


class AuthenticationProvider(Protocol):
    """认证提供者的最小接口，后续 OIDC 实现仅需替换认证步骤。"""

    provider_id: str


class LocalAuthenticationProvider:
    """当前唯一启用的本地账号认证提供者。"""

    provider_id = LOCAL_AUTH_PROVIDER

    def authenticate_account(
        self,
        username: str,
        password: str,
        lookup_user: Callable[[str], Any | None],
        verify_password: Callable[[str, str], bool],
    ) -> Any | None:
        row = lookup_user(username)
        if row is None or not verify_password(str(row["password_hash"]), password):
            return None
        return row


class OidcAuthenticationProvider:
    """未启用的 OIDC 占位提供者，禁止在配置前发起任何网络行为。"""

    provider_id = OIDC_AUTH_PROVIDER

    def __init__(self, config: EnterpriseAuthConfig = DEFAULT_ENTERPRISE_AUTH_CONFIG) -> None:
        self.config = config

    def status(self) -> dict[str, Any]:
        return {
            "provider": self.provider_id,
            "enabled": False,
            "status": "not_configured",
            "label": "统一认证：未配置（后续由 IT 对接）",
            "network_access": False,
            "identity_fields": list(IDENTITY_FIELDS),
        }

    def begin_login(self) -> None:
        raise RuntimeError("统一认证尚未配置，当前仅支持本地账号。")


class AuthenticationRegistry:
    """认证提供者装配点；当前固定本地认证，后续由部署配置切换。"""

    def __init__(self) -> None:
        self.local = LocalAuthenticationProvider()
        self.oidc = OidcAuthenticationProvider()

    def active_provider_id(self) -> str:
        return self.local.provider_id

    def enterprise_status(self) -> dict[str, Any]:
        status = self.oidc.status()
        status["active_provider"] = self.active_provider_id()
        return status


AUTHENTICATION = AuthenticationRegistry()
