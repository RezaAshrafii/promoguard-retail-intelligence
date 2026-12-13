"""Deployment boundary and pilot access policy.

The default remains a loopback-only local demo.  A single-tenant pilot can be
enabled explicitly with environment variables; it is intentionally a service
credential boundary, not a substitute for an identity provider or a
multi-tenant account system.
"""

from __future__ import annotations

import hmac
import os
import re
from dataclasses import dataclass
from typing import Literal, cast

DeploymentScope = Literal["local_demo_only", "single_tenant_pilot"]
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9-]{1,63}$")
_MIN_API_KEY_LENGTH = 32


@dataclass(frozen=True)
class AccessContext:
    """The non-secret identity attached to a request and stored object."""

    deployment_scope: DeploymentScope
    organization_id: str | None = None
    principal_id: str | None = None


@dataclass(frozen=True)
class DeploymentConfig:
    """Validated deployment settings loaded from the process environment."""

    scope: DeploymentScope
    api_key: str | None = None
    organization_id: str | None = None
    principal_id: str | None = None
    allow_non_loopback: bool = False

    @classmethod
    def from_environment(cls) -> DeploymentConfig:
        raw_scope = os.environ.get("PROMOGUARD_DEPLOYMENT_SCOPE", "local_demo_only").strip()
        scope = cast(DeploymentScope, raw_scope)
        return cls(
            scope=scope,
            api_key=os.environ.get("PROMOGUARD_PILOT_API_KEY"),
            organization_id=os.environ.get("PROMOGUARD_PILOT_ORGANIZATION_ID"),
            principal_id=os.environ.get("PROMOGUARD_PILOT_PRINCIPAL_ID"),
            allow_non_loopback=_env_bool("PROMOGUARD_PILOT_ALLOW_NON_LOOPBACK", False),
        )

    def validation_error(self) -> str | None:
        if self.scope not in {"local_demo_only", "single_tenant_pilot"}:
            return "PROMOGUARD_DEPLOYMENT_SCOPE has an unsupported value."
        if self.scope == "local_demo_only":
            return None
        if not self.api_key or len(self.api_key) < _MIN_API_KEY_LENGTH:
            return "PROMOGUARD_PILOT_API_KEY must be configured with a long secret."
        if not self.organization_id or not _IDENTIFIER.fullmatch(self.organization_id):
            return "PROMOGUARD_PILOT_ORGANIZATION_ID must be a safe organization identifier."
        if not self.principal_id or not _IDENTIFIER.fullmatch(self.principal_id):
            return "PROMOGUARD_PILOT_PRINCIPAL_ID must be a safe principal identifier."
        return None

    def context(self) -> AccessContext:
        if self.scope == "single_tenant_pilot":
            return AccessContext(
                deployment_scope=self.scope,
                organization_id=self.organization_id,
                principal_id=self.principal_id,
            )
        return AccessContext(deployment_scope="local_demo_only")

    def matches_bearer(self, token: str | None) -> bool:
        return bool(
            self.scope == "single_tenant_pilot"
            and self.api_key
            and token
            and hmac.compare_digest(token, self.api_key)
        )


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def bearer_token(headers: list[tuple[bytes, bytes]]) -> str | None:
    """Return a strict bearer token without exposing the header value in logs."""
    for name, value in headers:
        if name.lower() != b"authorization":
            continue
        try:
            text = value.decode("ascii")
        except UnicodeDecodeError:
            return None
        scheme, separator, token = text.partition(" ")
        if separator and scheme.lower() == "bearer" and token and " " not in token:
            return token
        return None
    return None


def is_public_path(path: str, method: str) -> bool:
    """Health probes and CORS preflight never carry customer data."""
    return method.upper() == "OPTIONS" or path in {"/health", "/ready"}
