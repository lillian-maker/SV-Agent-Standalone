from __future__ import annotations

import io
import json
import subprocess
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

from app.adapters.sagepack import (
    MANIFEST_FILENAME,
    OfficialKeyRingEntry,
    OfficialPublicKeyRing,
    SagepackVerificationError,
    build_sagepack,
    strict_canonical_json,
    verify_sagepack,
)
from tests.contracts.loader import build_validator, load_schema

REPO_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_FILE = "docs/contracts/schemas/sage-artifact-bundle-v1.schema.json"


def _ephemeral_keypair() -> tuple[bytes, str]:
    private_key = Ed25519PrivateKey.generate()
    private_pem = private_key.private_bytes(
        encoding=Encoding.PEM,
        format=PrivateFormat.PKCS8,
        encryption_algorithm=NoEncryption(),
    )
    public_pem = (
        private_key.public_key()
        .public_bytes(encoding=Encoding.PEM, format=PublicFormat.SubjectPublicKeyInfo)
        .decode("utf-8")
    )
    return private_pem, public_pem


def _ring(
    key_id: str,
    public_pem: str,
    *,
    status: str = "active",
    not_before: str | None = None,
    not_after: str | None = None,
) -> OfficialPublicKeyRing:
    return OfficialPublicKeyRing(
        ring_version="1.0.0",
        keys=(
            OfficialKeyRingEntry(
                key_id=key_id,
                signature_alg="ed25519",
                public_key_pem=public_pem,
                status=status,  # type: ignore[arg-type]
                introduced_epoch="1.4",
                not_before=not_before,
                not_after=not_after,
            ),
        ),
    )


def _rewrite_zip(bundle_bytes: bytes, mutator: object) -> bytes:
    with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zin:
        entries = {name: zin.read(name) for name in zin.namelist()}
    mutator(entries)  # type: ignore[operator]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data in entries.items():
            zout.writestr(name, data)
    return out.getvalue()


def test_sagepack_manifest_key_ring_and_verification_match_schema() -> None:
    schema = load_schema(SCHEMA_FILE)
    manifest_validator = build_validator(
        {"$schema": schema["$schema"], "$defs": schema["$defs"], "$ref": "#/$defs/SagepackManifest"}
    )
    ring_validator = build_validator(
        {
            "$schema": schema["$schema"],
            "$defs": schema["$defs"],
            "$ref": "#/$defs/OfficialPublicKeyRing",
        }
    )
    result_validator = build_validator(
        {
            "$schema": schema["$schema"],
            "$defs": schema["$defs"],
            "$ref": "#/$defs/BundleVerificationResult",
        }
    )

    priv_pem, pub_pem = _ephemeral_keypair()
    key_ring = _ring("test-key-01", pub_pem)
    assert list(ring_validator.iter_errors(key_ring.to_contract_dict())) == []

    bundle = build_sagepack(
        bundle_id="review-00000000-0000-4000-8000-000000000099",
        bundle_version="1.0.0",
        artifact_kind="workflow",
        files={
            "review.json": b'{"verdict":"pass"}',
            "project.json": b'{"title":"Demo Product"}',
        },
        signing_key_id="test-key-01",
        private_key_pem=priv_pem,
        created_at=datetime(2026, 12, 26, 1, 0, 0, tzinfo=UTC),
    )

    with zipfile.ZipFile(io.BytesIO(bundle), "r") as zf:
        manifest = json.loads(zf.read(MANIFEST_FILENAME).decode("utf-8"))
    assert list(manifest_validator.iter_errors(manifest)) == []
    assert "pinnedPublicKeyPem" not in manifest
    assert "publicKeyPem" not in manifest
    assert "trustSelfSigned" not in manifest

    result = verify_sagepack(bundle, key_ring=key_ring)
    assert list(result_validator.iter_errors(result.to_contract_dict())) == []
    assert result.verified is True
    assert result.key_id == "test-key-01"


def test_sagepack_rejects_single_byte_tampering_and_extra_files() -> None:
    priv_pem, pub_pem = _ephemeral_keypair()
    key_ring = _ring("test-key-02", pub_pem)
    bundle = build_sagepack(
        bundle_id="bundle-tamper-check",
        bundle_version="1.0.0",
        artifact_kind="workflow",
        files={"review.json": b'{"verdict":"pass"}'},
        signing_key_id="test-key-02",
        private_key_pem=priv_pem,
    )

    # Flip 1 byte in payload file
    tampered_payload = _rewrite_zip(
        bundle,
        lambda entries: entries.__setitem__(
            "review.json", bytes([entries["review.json"][0] ^ 0x01]) + entries["review.json"][1:]
        ),
    )
    with pytest.raises(SagepackVerificationError) as exc_info:
        verify_sagepack(tampered_payload, key_ring=key_ring)
    assert exc_info.value.reason == "file_sha256_mismatch"

    # Flip 1 byte in manifest (bundle_version)
    def _mutate_manifest(entries: dict[str, bytes]) -> None:
        m = json.loads(entries[MANIFEST_FILENAME].decode("utf-8"))
        m["bundle_version"] = "1.0.1"
        entries[MANIFEST_FILENAME] = strict_canonical_json(m)

    with pytest.raises(SagepackVerificationError) as exc_info:
        verify_sagepack(_rewrite_zip(bundle, _mutate_manifest), key_ring=key_ring)
    assert exc_info.value.reason == "signature_mismatch"

    # Inject unmanifested extra file
    with pytest.raises(SagepackVerificationError) as exc_info:
        verify_sagepack(
            _rewrite_zip(bundle, lambda entries: entries.__setitem__("extra.txt", b"x")),
            key_ring=key_ring,
        )
    assert exc_info.value.reason == "file_sha256_mismatch"


@pytest.mark.parametrize(
    "forbidden_field",
    ["pinnedPublicKeyPem", "publicKeyPem", "trustSelfSigned"],
)
def test_sagepack_rejects_bundle_supplied_public_key_fields(forbidden_field: str) -> None:
    priv_pem, pub_pem = _ephemeral_keypair()
    key_ring = _ring("test-key-03", pub_pem)
    bundle = build_sagepack(
        bundle_id="bundle-forbidden-field",
        bundle_version="1.0.0",
        artifact_kind="workflow",
        files={"a.txt": b"hello"},
        signing_key_id="test-key-03",
        private_key_pem=priv_pem,
    )

    def _inject(entries: dict[str, bytes]) -> None:
        m = json.loads(entries[MANIFEST_FILENAME].decode("utf-8"))
        m[forbidden_field] = pub_pem if forbidden_field != "trustSelfSigned" else True
        entries[MANIFEST_FILENAME] = strict_canonical_json(m)

    with pytest.raises(SagepackVerificationError) as exc_info:
        verify_sagepack(_rewrite_zip(bundle, _inject), key_ring=key_ring)
    assert exc_info.value.reason == "response_supplied_pinnedPublicKeyPem_rejected"


def test_sagepack_key_ring_states_and_validity_window() -> None:
    priv_pem, pub_pem = _ephemeral_keypair()
    bundle = build_sagepack(
        bundle_id="bundle-keyring-states",
        bundle_version="1.0.0",
        artifact_kind="workflow",
        files={"a.txt": b"hello"},
        signing_key_id="test-key-04",
        private_key_pem=priv_pem,
    )

    with pytest.raises(SagepackVerificationError) as exc_unknown:
        verify_sagepack(bundle, key_ring=_ring("other-key", pub_pem))
    assert exc_unknown.value.reason == "unknown_kid"

    with pytest.raises(SagepackVerificationError) as exc_revoked:
        verify_sagepack(bundle, key_ring=_ring("test-key-04", pub_pem, status="revoked"))
    assert exc_revoked.value.reason == "revoked_kid"

    with pytest.raises(SagepackVerificationError) as exc_rotated:
        verify_sagepack(bundle, key_ring=_ring("test-key-04", pub_pem, status="rotated"))
    assert exc_rotated.value.reason == "rotated_kid_rejected"

    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)
    future = (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    past = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    with pytest.raises(SagepackVerificationError) as exc_future:
        verify_sagepack(
            bundle,
            key_ring=_ring("test-key-04", pub_pem, not_before=future),
            now=now,
        )
    assert exc_future.value.reason == "revoked_kid"

    with pytest.raises(SagepackVerificationError) as exc_expired:
        verify_sagepack(
            bundle,
            key_ring=_ring("test-key-04", pub_pem, not_after=past),
            now=now,
        )
    assert exc_expired.value.reason == "revoked_kid"


def test_repo_contains_no_private_key_material() -> None:
    headers = [
        "BEGIN PRIVATE KEY",
        "BEGIN RSA PRIVATE KEY",
        "BEGIN EC PRIVATE KEY",
        "BEGIN OPENSSH PRIVATE KEY",
        "BEGIN ENCRYPTED PRIVATE KEY",
    ]
    # Assemble pattern dynamically so this test file itself never contains a literal header
    marker_prefix = "-----"
    patterns = [f"{marker_prefix}{h}" for h in headers]

    tracked = subprocess.run(
        ["git", "ls-files"],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout.splitlines()

    hits: list[str] = []
    for rel in tracked:
        path = REPO_ROOT / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for pat in patterns:
            if pat in text:
                hits.append(rel)
                break
    assert hits == [], f"Private key material found in tracked files: {hits}"


async def test_review_sagepack_endpoint_wraps_redacted_bundle_and_verifies(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from collections.abc import AsyncIterator
    from unittest.mock import AsyncMock, patch
    from uuid import UUID, uuid4

    from httpx import ASGITransport, AsyncClient
    from pydantic import SecretStr

    from app.adapters.db.session import get_db_session
    from app.api.account_context import get_account_context
    from app.api.routes import sagepack as sagepack_route
    from app.domain.tenancy import AccountContext
    from app.main import create_app
    from app.settings import settings
    from tests.helpers.local_oidc import TEST_CLIENT_ID, LocalTestOidcIssuer

    priv_pem, pub_pem = _ephemeral_keypair()
    key_file = tmp_path / "ephemeral_ed25519.key"
    key_file.write_bytes(priv_pem)
    key_ring = _ring("ephemeral-api-01", pub_pem)

    tenant_id = UUID("11111111-1111-4111-8111-111111111111")
    project_id = uuid4()
    fake_token = "test-sagepack-access-token"
    issuer = LocalTestOidcIssuer()

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "access_token", SecretStr(fake_token))
    monkeypatch.setattr(settings, "access_token_tenant_id", str(tenant_id))
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", TEST_CLIENT_ID)
    monkeypatch.setattr(settings, "sagepack_signing_key_id", "ephemeral-api-01")
    monkeypatch.setattr(settings, "sagepack_signing_private_key_file", str(key_file))

    redacted_zip = tmp_path / f"review-{project_id}.zip"
    with zipfile.ZipFile(redacted_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("review.json", '{"verdict":"pass","receipts_redacted":true}')
        zf.writestr("project.json", '{"title":"Redacted Demo"}')

    class _FakeReviewService:
        bundle = AsyncMock(return_value=redacted_zip)

    app = create_app()
    app.state.jwks_client = issuer.build_jwks_client()

    async def _fake_session() -> AsyncIterator[object]:
        yield object()

    async def _fake_ctx() -> AccountContext:
        return AccountContext(
            tenant_id=tenant_id,
            tenant_kind="organization",
            tenant_name="Test Tenant",
            role="owner",
            account_id=None,
            user_id="test-user",
            auth_source="oidc_bearer",
        )

    app.dependency_overrides[get_db_session] = _fake_session
    app.dependency_overrides[get_account_context] = _fake_ctx

    bearer = issuer.sign(
        sub="sagepack-test-sub",
        scope="desktop.commerce.read",
        client_id=TEST_CLIENT_ID,
    )

    with patch.object(sagepack_route, "_review_service", return_value=_FakeReviewService()):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Break-glass X-Access-Token is disabled by default under M2-3.
            denied = await client.get(
                f"/api/v1/video-projects/{project_id}/review/sagepack",
                headers={"X-Access-Token": fake_token},
            )
            assert denied.status_code == 401
            assert denied.json()["code"] == "desktop-bearer-required"

            # Valid Desktop Bearer succeeds.
            resp = await client.get(
                f"/api/v1/video-projects/{project_id}/review/sagepack",
                headers={"Authorization": f"Bearer {bearer}"},
            )

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/vnd.sage.sagepack+zip"
    verified = verify_sagepack(resp.content, key_ring=key_ring)
    assert verified.verified is True
    assert verified.key_id == "ephemeral-api-01"
    with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
        assert "review.json" in zf.namelist()
        assert "project.json" in zf.namelist()
        assert MANIFEST_FILENAME in zf.namelist()

