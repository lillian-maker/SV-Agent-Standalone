import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime

from app.settings import settings


@dataclass(frozen=True, slots=True)
class TencentCloudCredentials:
    secret_id: str
    secret_key: str
    token: str | None = None


def tencent_cloud_headers(
    *,
    credentials: TencentCloudCredentials,
    service: str,
    host: str,
    action: str,
    payload: bytes,
    version: str,
    timestamp: int | None = None,
    region: str | None = None,
    canonical_uri: str = "/",
    user_agent: str | None = None,
) -> dict[str, str]:
    """Build the signed headers for Tencent Cloud API 3.0 (TC3-HMAC-SHA256)."""

    request_timestamp = timestamp if timestamp is not None else int(datetime.now(UTC).timestamp())
    date = datetime.fromtimestamp(request_timestamp, UTC).strftime("%Y-%m-%d")
    canonical_headers = (
        f"content-type:application/json; charset=utf-8\nhost:{host}\nx-tc-action:{action.lower()}\n"
    )
    signed_headers = "content-type;host;x-tc-action"
    canonical_request = (
        f"POST\n{canonical_uri}\n\n{canonical_headers}\n"
        f"{signed_headers}\n{hashlib.sha256(payload).hexdigest()}"
    )
    credential_scope = f"{date}/{service}/tc3_request"
    string_to_sign = (
        f"TC3-HMAC-SHA256\n{request_timestamp}\n{credential_scope}\n"
        f"{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"
    )
    secret_date = hmac.new(
        ("TC3" + credentials.secret_key).encode("utf-8"),
        date.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    secret_service = hmac.new(
        secret_date,
        service.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    secret_signing = hmac.new(
        secret_service,
        b"tc3_request",
        hashlib.sha256,
    ).digest()
    signature = hmac.new(
        secret_signing,
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    headers = {
        "Authorization": (
            f"TC3-HMAC-SHA256 Credential={credentials.secret_id}/"
            f"{credential_scope}, SignedHeaders={signed_headers}, "
            f"Signature={signature}"
        ),
        "Content-Type": "application/json; charset=utf-8",
        "Host": host,
        "User-Agent": user_agent or settings.provider_user_agent,
        "X-TC-Action": action,
        "X-TC-Timestamp": str(request_timestamp),
        "X-TC-Version": version,
    }
    if region:
        headers["X-TC-Region"] = region
    if credentials.token:
        headers["X-TC-Token"] = credentials.token
    return headers
