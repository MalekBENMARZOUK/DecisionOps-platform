from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from decisionops.core.config import ApiPrincipalSettings
from decisionops.schemas.common import PrincipalRole
from decisionops.services import principal_store


def _principal_settings() -> list[ApiPrincipalSettings]:
    return [
        ApiPrincipalSettings(
            principal_id="ops-admin",
            tenant_id="tenant-a",
            api_key_hash=principal_store.hash_api_key("secret-key"),
            roles=["admin"],
            allowed_model_keys=["charging-scheduler"],
        )
    ]


def test_hash_api_key_produces_salted_format() -> None:
    hashed = principal_store.hash_api_key("secret-key")
    assert ":" in hashed, "New hashes must use salt_hex:hash_hex format"
    salt_hex, hash_hex = hashed.split(":", 1)
    assert len(bytes.fromhex(salt_hex)) == 16
    assert len(hash_hex) == 64


def test_hash_api_key_produces_unique_salts() -> None:
    h1 = principal_store.hash_api_key("secret-key")
    h2 = principal_store.hash_api_key("secret-key")
    assert h1 != h2, "Each call must produce a different salt"


def test_verify_api_key_accepts_new_format() -> None:
    hashed = principal_store.hash_api_key("secret-key")
    assert principal_store.verify_api_key("secret-key", hashed) is True
    assert principal_store.verify_api_key("wrong-key", hashed) is False


def test_verify_api_key_accepts_legacy_static_salt() -> None:
    import hashlib

    legacy_hash = hashlib.pbkdf2_hmac(
        "sha256", b"secret-key", b"decisionops-api-key", 260_000
    ).hex()
    assert principal_store.verify_api_key("secret-key", legacy_hash) is True


def test_verify_api_key_accepts_legacy_sha256() -> None:
    import hashlib

    sha256_hash = hashlib.sha256(b"secret-key").hexdigest()
    assert principal_store.verify_api_key("secret-key", sha256_hash) is True


def test_authenticate_returns_principal_context() -> None:
    store = principal_store.PrincipalStore(_principal_settings())

    principal = store.authenticate(api_key="secret-key")

    assert principal is not None
    assert principal.principal_id == "ops-admin"
    assert principal.roles == [PrincipalRole.ADMIN]
    assert principal.allowed_model_keys == ["charging-scheduler"]


def test_authenticate_returns_none_for_unknown_key() -> None:
    store = principal_store.PrincipalStore(_principal_settings())

    assert store.authenticate(api_key="wrong-key") is None


def test_load_principals_prefers_inline_json(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.dumps([settings.model_dump() for settings in _principal_settings()])
    settings = SimpleNamespace(principal_store_json=payload, principal_store_file=None)

    loaded = principal_store._load_principals(settings)

    assert len(loaded) == 1
    assert loaded[0].principal_id == "ops-admin"


def test_load_principals_reads_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    file_path = tmp_path / "principals.json"
    file_path.write_text(
        json.dumps([settings.model_dump() for settings in _principal_settings()]),
        encoding="utf-8",
    )
    settings = SimpleNamespace(principal_store_json=None, principal_store_file=file_path)

    loaded = principal_store._load_principals(settings)

    assert len(loaded) == 1
    assert loaded[0].tenant_id == "tenant-a"


def test_load_principals_returns_empty_without_config(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = SimpleNamespace(principal_store_json=None, principal_store_file=None)

    assert principal_store._load_principals(settings) == []


def test_get_principal_store_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    principal_store.clear_principal_store_cache()
    monkeypatch.setattr(
        principal_store,
        "get_settings",
        lambda: SimpleNamespace(principal_store_json=None, principal_store_file=None),
    )
    monkeypatch.setattr(principal_store, "_load_principals", lambda settings: _principal_settings())

    store_a = principal_store.get_principal_store()
    store_b = principal_store.get_principal_store()

    assert store_a is store_b
    principal_store.clear_principal_store_cache()


def test_get_principal_store_reloads_when_store_file_changes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    principal_store.clear_principal_store_cache()
    store_file = tmp_path / "principals.json"
    store_file.write_text(
        json.dumps([settings.model_dump() for settings in _principal_settings()]),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        principal_store,
        "get_settings",
        lambda: SimpleNamespace(principal_store_json=None, principal_store_file=store_file),
    )

    store_a = principal_store.get_principal_store()

    updated = _principal_settings()
    updated[0].principal_id = "rotated-admin"
    store_file.write_text(
        json.dumps([settings.model_dump() for settings in updated]),
        encoding="utf-8",
    )

    store_b = principal_store.get_principal_store()

    assert store_a is not store_b
    assert store_b.authenticate(api_key="secret-key").principal_id == "rotated-admin"
    principal_store.clear_principal_store_cache()