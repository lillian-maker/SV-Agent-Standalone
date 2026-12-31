#!/usr/bin/env bash
set -euo pipefail

IMAGE_TAG="${1:-}"
PORT="${2:-27180}"
CONTAINER_NAME="ffixf-web-verify-$$"

if [[ -z "${IMAGE_TAG}" ]]; then
  echo "Usage: $0 <web-image-tag> [host-port]" >&2
  exit 2
fi

cleanup() {
  docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "[verify-web-image] Starting ${CONTAINER_NAME} from ${IMAGE_TAG} on 127.0.0.1:${PORT}"
docker run -d --name "${CONTAINER_NAME}" -p "127.0.0.1:${PORT}:8080" "${IMAGE_TAG}" >/dev/null

BASE_URL="http://127.0.0.1:${PORT}"
ready=0
for _ in $(seq 1 30); do
  if curl -fsS -o /dev/null "${BASE_URL}/"; then
    ready=1
    break
  fi
  sleep 0.5
done
if [[ "${ready}" -ne 1 ]]; then
  echo "[verify-web-image] FAIL: container did not become ready" >&2
  docker logs "${CONTAINER_NAME}" >&2 || true
  exit 1
fi

assert_spa_route() {
  local route="$1"
  local tmp_hdr tmp_body code
  tmp_hdr="$(mktemp)"
  tmp_body="$(mktemp)"
  code="$(curl -sS -o "${tmp_body}" -D "${tmp_hdr}" -w "%{http_code}" "${BASE_URL}${route}")"
  if [[ "${code}" != "200" ]]; then
    echo "[verify-web-image] FAIL: ${route} returned HTTP ${code} (expected 200)" >&2
    cat "${tmp_hdr}" >&2
    rm -f "${tmp_hdr}" "${tmp_body}"
    exit 1
  fi
  if ! grep -q "/_studio/" "${tmp_body}"; then
    echo "[verify-web-image] FAIL: ${route} body does not reference /_studio/ Studio bundle" >&2
    rm -f "${tmp_hdr}" "${tmp_body}"
    exit 1
  fi
  if grep -q "新网页端前端正在准备中" "${tmp_body}"; then
    echo "[verify-web-image] FAIL: ${route} still serves placeholder HTML" >&2
    rm -f "${tmp_hdr}" "${tmp_body}"
    exit 1
  fi
  if ! grep -iq "^cache-control:.*no-store" "${tmp_hdr}"; then
    echo "[verify-web-image] FAIL: ${route} missing no-store Cache-Control header" >&2
    cat "${tmp_hdr}" >&2
    rm -f "${tmp_hdr}" "${tmp_body}"
    exit 1
  fi
  if ! grep -iq "^x-content-type-options: *nosniff" "${tmp_hdr}"; then
    echo "[verify-web-image] FAIL: ${route} missing X-Content-Type-Options header" >&2
    cat "${tmp_hdr}" >&2
    rm -f "${tmp_hdr}" "${tmp_body}"
    exit 1
  fi
  echo "[PASS] SPA ${route} -> 200 index.html (no-store + security headers)"
  rm -f "${tmp_hdr}" "${tmp_body}"
}

for route in "/" "/assets" "/assets/" "/projects/demo-123" "/products/demo-456" "/billing" "/account"; do
  assert_spa_route "${route}"
done

INDEX_HTML="$(curl -fsS "${BASE_URL}/")"
ENTRY_JS="$(printf '%s' "${INDEX_HTML}" | grep -oE '/_studio/[^"'\'' ]+\.js' | head -n 1 || true)"
ENTRY_CSS="$(printf '%s' "${INDEX_HTML}" | grep -oE '/_studio/[^"'\'' ]+\.css' | head -n 1 || true)"
if [[ -z "${ENTRY_JS}" || -z "${ENTRY_CSS}" ]]; then
  echo "[verify-web-image] FAIL: could not extract entry JS/CSS under /_studio/" >&2
  exit 1
fi

assert_static_immutable() {
  local asset="$1"
  local tmp_hdr code
  tmp_hdr="$(mktemp)"
  code="$(curl -sS -o /dev/null -D "${tmp_hdr}" -w "%{http_code}" "${BASE_URL}${asset}")"
  if [[ "${code}" != "200" ]]; then
    echo "[verify-web-image] FAIL: ${asset} returned HTTP ${code} (expected 200)" >&2
    rm -f "${tmp_hdr}"
    exit 1
  fi
  if ! grep -iq "^cache-control:.*immutable" "${tmp_hdr}" || ! grep -iq "^cache-control:.*max-age=31536000" "${tmp_hdr}"; then
    echo "[verify-web-image] FAIL: ${asset} missing long immutable Cache-Control header" >&2
    cat "${tmp_hdr}" >&2
    rm -f "${tmp_hdr}"
    exit 1
  fi
  echo "[PASS] STATIC ${asset} -> 200 (public, max-age=31536000, immutable)"
  rm -f "${tmp_hdr}"
}

assert_static_immutable "${ENTRY_JS}"
assert_static_immutable "${ENTRY_CSS}"

assert_status() {
  local route="$1"
  local expected="$2"
  local code
  code="$(curl -sS -o /dev/null -w "%{http_code}" "${BASE_URL}${route}")"
  if [[ "${code}" != "${expected}" ]]; then
    echo "[verify-web-image] FAIL: ${route} returned HTTP ${code} (expected ${expected})" >&2
    exit 1
  fi
  echo "[PASS] ${route} -> ${code}"
}

assert_status "/_studio/does-not-exist.js" "404"
assert_status "/_studio/" "404"
assert_status "/ops/assets/does-not-exist.js" "404"
assert_status "/mcp/v1" "404"
assert_status "/console/mcp/v1" "404"
assert_status "/metrics" "404"
assert_status "/ops/" "403"
assert_status "/ops/assets" "403"
assert_status "/ops/assets/" "403"

EMBED_HDR="$(curl -sS -o /dev/null -D - "${BASE_URL}/embed/review")"
if ! printf '%s' "${EMBED_HDR}" | head -n 1 | grep -q "302"; then
  echo "[verify-web-image] FAIL: /embed/review did not return 302" >&2
  printf '%s\n' "${EMBED_HDR}" >&2
  exit 1
fi
if ! printf '%s' "${EMBED_HDR}" | grep -iq "^location: */ops/embed/review"; then
  echo "[verify-web-image] FAIL: /embed/review Location mismatch" >&2
  printf '%s\n' "${EMBED_HDR}" >&2
  exit 1
fi
echo "[PASS] /embed/review -> 302 /ops/embed/review"

# Verify /ops/ and /ops/assets return 200 via container loopback (default ACL).
for ops_route in "/ops/" "/ops/assets" "/ops/assets/"; do
  ops_code="$(docker exec "${CONTAINER_NAME}" wget -S -O /dev/null "http://127.0.0.1:8080${ops_route}" 2>&1 | awk '/HTTP\//{code=$2} END{print code}')"
  if [[ "${ops_code}" != "200" ]]; then
    echo "[verify-web-image] FAIL: loopback ${ops_route} returned HTTP ${ops_code} (expected 200)" >&2
    exit 1
  fi
  echo "[PASS] LOOPBACK ${ops_route} -> 200"
done

# Inspect /usr/share/nginx/html inside image for zero .map, placeholder, and mock/MSW markers.
MAP_COUNT="$(docker exec "${CONTAINER_NAME}" sh -c "find /usr/share/nginx/html -name '*.map' | wc -l" | tr -d ' ')"
if [[ "${MAP_COUNT}" != "0" ]]; then
  echo "[verify-web-image] FAIL: found ${MAP_COUNT} .map file(s) inside image" >&2
  exit 1
fi
echo "[PASS] IMAGE zero .map files"

MARKER_HITS="$(docker exec "${CONTAINER_NAME}" sh -c '
  set -e
  files="$(find /usr/share/nginx/html -path /usr/share/nginx/html/ops -prune -o -type f \( -name "*.html" -o -name "*.js" -o -name "*.css" \) -print)"
  [ -n "$files" ] || { echo "NO_FILES_FOUND" >&2; exit 2; }
  printf "%s\n" "$files" | xargs grep -nE "新网页端前端正在准备中|mockServiceWorker|setupServer|setupWorker|createMockApiMiddleware|sv_studio_mock_session" || true
')"
if [[ -n "${MARKER_HITS}" ]]; then
  echo "[verify-web-image] FAIL: found placeholder or mock/MSW marker in Studio bundle:" >&2
  printf '%s\n' "${MARKER_HITS}" >&2
  exit 1
fi
echo "[PASS] IMAGE zero placeholder and zero mock/MSW markers in Studio bundle"

# Verify trusted/untrusted X-Forwarded-Proto forwarding against an isolated echo upstream (F-ACC-R1-001).
PROTO_NET="ffixr1-verify-net-$$"
PROTO_API="ffixr1-verify-api-$$"
PROTO_WEB_TRUSTED="ffixr1-verify-web-t-$$"
PROTO_WEB_UNTRUSTED="ffixr1-verify-web-u-$$"
PROTO_WEB_EMPTY="ffixr1-verify-web-e-$$"
cleanup_proto() {
  docker rm -f "${PROTO_WEB_TRUSTED}" "${PROTO_WEB_UNTRUSTED}" "${PROTO_WEB_EMPTY}" "${PROTO_API}" >/dev/null 2>&1 || true
  docker network rm "${PROTO_NET}" >/dev/null 2>&1 || true
  cleanup
}
trap cleanup_proto EXIT

docker network create "${PROTO_NET}" >/dev/null
docker run -d --name "${PROTO_API}" --network "${PROTO_NET}" --network-alias sv-agent-api \
  python:3.12-alpine python3 -c '
import http.server, json
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        proto = self.headers.get("X-Forwarded-Proto", "")
        body = json.dumps({"x_forwarded_proto": proto}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *_a): pass
http.server.HTTPServer(("0.0.0.0", 8000), H).serve_forever()
' >/dev/null

check_proto_case() {
  local cname="$1"
  local cidrs_env="$2"
  local send_proto="$3"
  local expected_proto="$4"
  local label="$5"
  local port="$((PORT + 1))"
  if [[ "${cidrs_env}" == "__DEFAULT__" ]]; then
    docker run -d --name "${cname}" --network "${PROTO_NET}" -p "127.0.0.1:${port}:8080" "${IMAGE_TAG}" >/dev/null
  else
    docker run -d --name "${cname}" --network "${PROTO_NET}" -e "REM_WEB_TRUSTED_PROTO_CIDRS=${cidrs_env}" -p "127.0.0.1:${port}:8080" "${IMAGE_TAG}" >/dev/null
  fi
  local ok=0
  for _ in $(seq 1 30); do
    if curl -fsS -o /dev/null "http://127.0.0.1:${port}/"; then ok=1; break; fi
    sleep 0.5
  done
  if [[ "${ok}" -ne 1 ]]; then
    echo "[verify-web-image] FAIL: ${cname} did not become ready" >&2
    exit 1
  fi
  local resp
  resp="$(curl -fsS -H "X-Forwarded-Proto: ${send_proto}" "http://127.0.0.1:${port}/api/v1/auth/login")"
  if ! printf '%s' "${resp}" | grep -q "\"x_forwarded_proto\": \"${expected_proto}\""; then
    echo "[verify-web-image] FAIL: ${label} expected x_forwarded_proto=${expected_proto}, got: ${resp}" >&2
    exit 1
  fi
  echo "[PASS] X-Forwarded-Proto ${label} -> API saw ${expected_proto}"
  docker rm -f "${cname}" >/dev/null 2>&1 || true
}

check_proto_case "${PROTO_WEB_TRUSTED}" "__DEFAULT__" "https" "https" "trusted peer sends https"
check_proto_case "${PROTO_WEB_UNTRUSTED}" "198.51.100.1/32" "https" "http" "untrusted peer spoofs https"
check_proto_case "${PROTO_WEB_EMPTY}" "" "https" "http" "empty REM_WEB_TRUSTED_PROTO_CIDRS rejects spoofed https"

echo "[verify-web-image] ALL CHECKS PASSED"
