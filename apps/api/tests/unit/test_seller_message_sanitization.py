"""F-ACC-011 guard test: forbid internal/HTTP/provider/cost terms in seller-facing messages.

Blocklist sources:
- Audit-SV F-ACC-011 (seller_message leaking 'Store', 'JSON', '部分路径返回 400')
- Soul D04-05 seller sanitization contract (no provider/model/cost/internal terms)
- docs/product/studio/event-stream-contract.md §2.4 (no URLs/paths/provider/cost)
"""

from __future__ import annotations

import re

from app.api.routes.studio import _shot_error_user_message
from app.domain.sage_contracts.error_codes import (
    ERROR_CODE_MAPPINGS,
    SOUL_SELLER_MESSAGES,
)

# Source-documented blocklist patterns for seller-visible copy.
_SELLER_MESSAGE_FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("internal_store_term", re.compile(r"\bStore\b", re.IGNORECASE)),
    ("internal_mcp_term", re.compile(r"\bMCP\b")),
    ("internal_governance_term", re.compile(r"\bgovernance\b", re.IGNORECASE)),
    ("internal_path_phrase", re.compile(r"部分路径|子路径|请求形状")),
    ("http_protocol_term", re.compile(r"\bHTTP\b", re.IGNORECASE)),
    ("json_serialization_term", re.compile(r"\bJSON\b", re.IGNORECASE)),
    ("http_header_term", re.compile(r"Content-Length|Authorization|X-CSRF-Token", re.IGNORECASE)),
    ("http_method_term", re.compile(r"\b(?:GET|POST|PUT|PATCH|DELETE)\b")),
    ("http_status_code", re.compile(r"\b(?:400|401|402|403|404|409|410|415|422|426|429|500|502|503|504)\b")),
    ("url_or_host_path", re.compile(r"https?://|/api/|/Users/|/tmp/|/var/")),
    ("internal_size_jargon", re.compile(r"64KiB|KiB|MiB")),
    (
        "provider_or_infra_name",
        re.compile(
            r"\b(?:TokenHub|Seedance|PixVerse|Kling|Vidu|Tencent|OpenAI|Logto|COS|Fernet|Redis|Celery|PostgreSQL|FFmpeg)\b",
            re.IGNORECASE,
        ),
    ),
    ("cost_term", re.compile(r"成本价|毛利|cost_cny|cost_basis")),
)


def _find_violations(text: str) -> list[str]:
    hits: list[str] = []
    for label, pattern in _SELLER_MESSAGE_FORBIDDEN_PATTERNS:
        m = pattern.search(text)
        if m is not None:
            hits.append(f"{label}({m.group(0)!r})")
    return hits


def test_all_soul_seller_messages_are_free_of_internal_terms() -> None:
    violations: list[str] = []
    for code, msg in sorted(SOUL_SELLER_MESSAGES.items()):
        hits = _find_violations(msg)
        if hits:
            violations.append(f"SOUL_SELLER_MESSAGES[{code!r}]: {', '.join(hits)} -> {msg!r}")
    assert not violations, "\n".join(violations)


def test_all_error_code_mapping_seller_messages_are_free_of_internal_terms() -> None:
    violations: list[str] = []
    for code, mapping in sorted(ERROR_CODE_MAPPINGS.items()):
        hits = _find_violations(mapping.seller_message)
        if hits:
            violations.append(
                f"ERROR_CODE_MAPPINGS[{code!r}]: {', '.join(hits)} -> {mapping.seller_message!r}"
            )
    assert not violations, "\n".join(violations)


def test_all_studio_shot_user_messages_are_free_of_internal_terms() -> None:
    violations: list[str] = []
    for code in sorted(ERROR_CODE_MAPPINGS.keys()):
        msg = _shot_error_user_message(code)
        if not msg:
            continue
        hits = _find_violations(msg)
        if hits:
            violations.append(f"_shot_error_user_message({code!r}): {', '.join(hits)} -> {msg!r}")
    assert not violations, "\n".join(violations)
