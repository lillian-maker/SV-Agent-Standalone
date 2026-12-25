# ADR 0010: Default-Deny Access Guard and Resource-Scoped Media Tickets

- Status: Accepted (M1-1)
- Date: 2026-12-25

## Context

Prior to M1, 57 of 60 HTTP routes had no authentication guard and the 3 provider-settings write routes failed open when `REM_SETTINGS_WRITE_TOKEN` was unset or blank, using a non-constant-time comparison. Production compose defaulted database passwords to `local-development-only`, ran the Web Nginx container as root, and exposed `/docs`, `/redoc`, and `/openapi.json` unconditionally.

## Decision

1. **Two-layer defense in depth with application-level default deny**: Register `AccessGuardMiddleware` inside `create_app()` ahead of routing. Only `GET/HEAD /health/live` and `GET/HEAD /health/ready` are exempt; every future route is protected automatically. Reverse-proxy/VPN controls remain a complementary outer layer.
2. **Access credential header**: M1 accepts `X-Access-Token` exclusively (never URL/query/Cookie). `REM_ACCESS_TOKEN` is intentionally separate from M2's `Authorization: Bearer` OIDC JWT header to preserve a single swap point.
3. **Fail-closed settings write protection & constant-time checks**: `require_settings_write_access` rejects missing/blank tokens in every environment. All token comparisons use `hmac.compare_digest` with non-short-circuiting primary + `*_PREVIOUS` slots for zero-downtime rotation.
4. **Production startup lockdown**: When `REM_ENVIRONMENT=production`, `create_app()` refuses to start if `REM_ACCESS_TOKEN`, `REM_SETTINGS_WRITE_TOKEN`, or `REM_CREDENTIAL_ENCRYPTION_KEY` is missing/blank, or if `REM_DATABASE_URL` contains `local-development-only`, and disables `/docs`, `/redoc`, and `/openapi.json`.
5. **Headerless browser media/download resources**: Add `POST /api/v1/auth/resource-tickets` (protected by the main guard) for the 6 closed file/stream/export endpoints. It mints a stateless short-lived HMAC-SHA256 ticket bound to the SHA-256 digest of the canonical resource path and delivers it via a same-origin `HttpOnly; SameSite=Strict` cookie (`sv_rt_<hash>`). Tickets never appear in URLs, query strings, or access logs, support Range playback, and reject cross-resource reuse with `403 RESOURCE_TICKET_SCOPE_MISMATCH`.

## Consequences & M2 Migration Boundary

- **Replaced in M2**: `X-Access-Token` verification inside `AccessGuardMiddleware`, the single `accessAuthHeaders()` helper in `apps/web/src/api/client.ts`, and the frontend M1 token prompt banner.
- **Retained in M2**: The default-deny middleware skeleton, explicit health exemption list, resource-ticket cookie mechanism (upgraded to require Bearer when minting), production fail-closed startup and docs lockdown, constant-time emergency write protection, hardened prod compose, non-root Web container, and redacted operations documentation.
