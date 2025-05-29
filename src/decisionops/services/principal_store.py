from __future__ import annotations

import hashlib
import hmac
import json
import os
from functools import lru_cache
from pathlib import Path

from pydantic import TypeAdapter

from decisionops.core.config import ApiPrincipalSettings, Settings, get_settings
from decisionops.core.logging import get_logger
from decisionops.schemas.auth import PrincipalContext
from decisionops.schemas.common import PrincipalRole

PRINCIPAL_LIST_ADAPTER = TypeAdapter(list[ApiPrincipalSettings])
_logger = get_logger(__name__)

_PBKDF2_ITERATIONS = 260_000
_PBKDF2_SALT_LENGTH = 16

_LEGACY_STATIC_SALT = b"decisionops-api-key"


def hash_api_key(api_key: str) -> str:
    salt = os.urandom(_PBKDF2_SALT_LENGTH)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        api_key.encode("utf-8"),
        salt,
        _PBKDF2_ITERATIONS,
    )
    return f"{salt.hex()}:{dk.hex()}"


def verify_api_key(api_key: str, stored_hash: str) -> bool:
    if ":" in stored_hash:
        salt_hex, expected_hex = stored_hash.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            api_key.encode("utf-8"),
            salt,
            _PBKDF2_ITERATIONS,
        )
        return hmac.compare_digest(dk.hex(), expected_hex)

    legacy_pbkdf2 = hashlib.pbkdf2_hmac(
        "sha256",
        api_key.encode("utf-8"),
        _LEGACY_STATIC_SALT,
        _PBKDF2_ITERATIONS,
    ).hex()
    if hmac.compare_digest(stored_hash, legacy_pbkdf2):
        return True

    legacy_sha256 = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
    return hmac.compare_digest(stored_hash, legacy_sha256)


class PrincipalStore:
    def __init__(self, principals: list[ApiPrincipalSettings]) -> None:
        self._principals = principals

    def authenticate(self, *, api_key: str) -> PrincipalContext | None:
        for principal in self._principals:
            if not verify_api_key(api_key, principal.api_key_hash):
                continue
            return PrincipalContext(
                principal_id=principal.principal_id,
                tenant_id=principal.tenant_id,
                roles=[PrincipalRole(role) for role in principal.roles],
                allowed_model_keys=principal.allowed_model_keys,
            )
        _logger.warning("auth.failed", reason="no_matching_principal")
        return None


def _load_principals(settings: Settings) -> list[ApiPrincipalSettings]:
    if settings.principal_store_json:
        return PRINCIPAL_LIST_ADAPTER.validate_python(json.loads(settings.principal_store_json))

    if settings.principal_store_file:
        raw_content = settings.principal_store_file.read_text(encoding="utf-8")
        return PRINCIPAL_LIST_ADAPTER.validate_python(json.loads(raw_content))

    return []


@lru_cache
def _get_cached_principal_store(
    cache_key: tuple[str | None, str | None, int | None, int | None],
) -> PrincipalStore:
    settings = get_settings()
    return PrincipalStore(_load_principals(settings))


def _principal_store_cache_key(
    settings: Settings,
) -> tuple[str | None, str | None, int | None, int | None]:
    if settings.principal_store_json:
        return (None, settings.principal_store_json, None, None)

    if settings.principal_store_file:
        file_path = Path(settings.principal_store_file)
        try:
            stat_result = file_path.stat()
            modified_at = stat_result.st_mtime_ns
            file_size = stat_result.st_size
        except FileNotFoundError:
            modified_at = None
            file_size = None
        return (str(file_path), None, modified_at, file_size)

    return (None, None, None, None)


def get_principal_store() -> PrincipalStore:
    settings = get_settings()
    return _get_cached_principal_store(_principal_store_cache_key(settings))


def clear_principal_store_cache() -> None:
    _get_cached_principal_store.cache_clear()