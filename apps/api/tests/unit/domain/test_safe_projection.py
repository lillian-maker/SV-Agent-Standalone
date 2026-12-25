import pytest

from app.domain.common.safe_projection import (
    SENSITIVE_QUERY_KEYS,
    UnsafeProjectionValueError,
    assert_safe_projection_value,
)

# Exhaustive checklist covering generic auth keys plus Tencent COS, Alibaba OSS,
# GCS, and AWS S3 / S3-compatible presigned URL query parameters.
REQUIRED_SENSITIVE_KEYS = (
    # Generic
    "access_token",
    "credential",
    "key",
    "sig",
    "signature",
    "token",
    # Tencent Cloud COS V5 + STS
    "q-sign-algorithm",
    "q-ak",
    "q-sign-time",
    "q-key-time",
    "q-header-list",
    "q-url-param-list",
    "q-signature",
    "x-cos-security-token",
    # Alibaba Cloud OSS V1 + STS
    "OSSAccessKeyId",
    "Signature",
    "Expires",
    "security-token",
    # Google Cloud Storage V2
    "GoogleAccessId",
    # AWS S3 / S3-compatible SigV2 + STS
    "AWSAccessKeyId",
    "SecurityToken",
    "x-amz-credential",
    "x-amz-signature",
)

PREFIX_SAMPLES = (
    "x-cos-meta-auth",
    "x-oss-signature-version",
    "x-oss-credential",
    "x-oss-date",
    "x-oss-expires",
    "x-oss-signature",
    "x-oss-additional-headers",
    "x-oss-security-token",
    "X-Goog-Algorithm",
    "X-Goog-Credential",
    "X-Goog-Date",
    "X-Goog-Expires",
    "X-Goog-SignedHeaders",
    "X-Goog-Signature",
    "X-Goog-Security-Token",
    "X-Amz-Algorithm",
    "X-Amz-Credential",
    "X-Amz-Date",
    "X-Amz-Expires",
    "X-Amz-SignedHeaders",
    "X-Amz-Signature",
    "X-Amz-Security-Token",
)


@pytest.mark.parametrize("param", REQUIRED_SENSITIVE_KEYS)
@pytest.mark.parametrize("variant", ["lower", "upper", "mixed"])
def test_blocks_every_sensitive_query_key_case_insensitively(
    param: str,
    variant: str,
) -> None:
    if variant == "lower":
        name = param.lower()
    elif variant == "upper":
        name = param.upper()
    else:
        name = "".join(
            ch.upper() if idx % 2 == 0 else ch.lower() for idx, ch in enumerate(param)
        )
    url = f"https://bucket.example.com/object.mp4?{name}=value123"
    with pytest.raises(UnsafeProjectionValueError):
        assert_safe_projection_value(url)


def test_blocks_empty_value_for_sensitive_param() -> None:
    url = "https://bucket.example.com/object.mp4?q-url-param-list="
    with pytest.raises(UnsafeProjectionValueError):
        assert_safe_projection_value(url)


def test_sensitive_query_keys_constant_includes_all_required_keys() -> None:
    expected_lower = {item.casefold() for item in REQUIRED_SENSITIVE_KEYS}
    assert expected_lower <= set(SENSITIVE_QUERY_KEYS)


@pytest.mark.parametrize("param", PREFIX_SAMPLES)
@pytest.mark.parametrize("variant", ["lower", "upper"])
def test_blocks_cloud_signature_prefixes_case_insensitively(
    param: str,
    variant: str,
) -> None:
    name = param.lower() if variant == "lower" else param.upper()
    url = f"https://storage.example.com/video.mp4?{name}=sigvalue"
    with pytest.raises(UnsafeProjectionValueError):
        assert_safe_projection_value(url)


@pytest.mark.parametrize(
    "presigned_url",
    [
        # Tencent Cloud COS V5
        (
            "https://demo-1250000000.cos.ap-singapore.myqcloud.com/a.mp4"
            "?q-sign-algorithm=sha1&q-ak=AKIDEXAMPLE&q-sign-time=1700000000%3B1700000900"
            "&q-key-time=1700000000%3B1700000900&q-header-list=host&q-url-param-list="
            "&q-signature=deadbeef0123&x-cos-security-token=STSTOKEN"
        ),
        # Alibaba Cloud OSS V1
        (
            "https://demo.oss-cn-hangzhou.aliyuncs.com/a.mp4"
            "?OSSAccessKeyId=LTAIEXAMPLE&Expires=1700000900&Signature=abc%3D"
            "&security-token=CAISEXAMPLE"
        ),
        # Alibaba Cloud OSS V4
        (
            "https://demo.oss-cn-hangzhou.aliyuncs.com/a.mp4"
            "?x-oss-signature-version=OSS4-HMAC-SHA256"
            "&x-oss-credential=LTAIEXAMPLE%2F20261203%2Fcn-hangzhou%2Foss%2Faliyun_v4_request"
            "&x-oss-date=20261203T034420Z&x-oss-expires=900"
            "&x-oss-additional-headers=host&x-oss-signature=70c542"
            "&x-oss-security-token=STSTOKEN"
        ),
        # GCS V2
        (
            "https://storage.googleapis.com/demo/a.mp4"
            "?GoogleAccessId=sa%40proj.iam.gserviceaccount.com&Expires=1700000900&Signature=abc%3D"
        ),
        # GCS V4
        (
            "https://storage.googleapis.com/demo/a.mp4"
            "?X-Goog-Algorithm=GOOG4-RSA-SHA256"
            "&X-Goog-Credential=sa%40proj.iam.gserviceaccount.com%2F20261203%2Fauto%2Fstorage%2Fgoog4_request"
            "&X-Goog-Date=20261203T120000Z&X-Goog-Expires=900&X-Goog-SignedHeaders=host"
            "&X-Goog-Signature=11ae9c61ca8"
        ),
        # AWS S3 SigV2
        (
            "https://demo.s3.amazonaws.com/a.mp4"
            "?AWSAccessKeyId=AKIAIOSFODNN7EXAMPLE&Expires=1700000900&Signature=abc%3D"
            "&SecurityToken=STSVAL"
        ),
        # AWS S3 SigV4
        (
            "https://demo.s3.amazonaws.com/a.mp4"
            "?X-Amz-Algorithm=AWS4-HMAC-SHA256"
            "&X-Amz-Credential=AKIAIOSFODNN7EXAMPLE%2F20261203%2Fus-east-1%2Fs3%2Faws4_request"
            "&X-Amz-Date=20261203T120000Z&X-Amz-Expires=900&X-Amz-SignedHeaders=host"
            "&X-Amz-Signature=deadbeef&X-Amz-Security-Token=STSVAL"
        ),
    ],
)
def test_blocks_realistic_cloud_presigned_urls(presigned_url: str) -> None:
    with pytest.raises(UnsafeProjectionValueError):
        assert_safe_projection_value(presigned_url)


def test_blocks_nested_dict_list_tuple_and_dict_key_vectors() -> None:
    cos_url = "https://b.cos.ap-guangzhou.myqcloud.com/a.mp4?q-ak=AKIDTEST&q-signature=sig"
    with pytest.raises(UnsafeProjectionValueError):
        assert_safe_projection_value({"nested": [{"items": (cos_url,)}]})
    with pytest.raises(UnsafeProjectionValueError):
        assert_safe_projection_value({cos_url: "ok"})


def test_blocks_userinfo_fragment_smuggling_paths_and_cookies() -> None:
    vectors = [
        "https://AKID:secret@example.com/file.mp4",
        "https://example.com/file.mp4#q-signature=deadbeef",
        "https://example.com/file.mp4#X-Amz-Signature=deadbeef",
        "See /Users/alice/private/secret.mp4",
        "Stored in /tmp/review-123.zip",
        r"Saved at C:\Users\alice\clip.mp4",
        "Cookie: session=abc",
        "Set-Cookie: sid=xyz",
    ]
    for value in vectors:
        with pytest.raises(UnsafeProjectionValueError, match="sensitive"):
            assert_safe_projection_value(value)


def test_allows_benign_urls_and_values() -> None:
    assert_safe_projection_value(
        {
            "title": "Bottle warmer",
            "url": "https://example.com/video.mp4?v=1&width=720",
            "items": ["final.mp4", "captions.srt", 42, True, None],
        }
    )
