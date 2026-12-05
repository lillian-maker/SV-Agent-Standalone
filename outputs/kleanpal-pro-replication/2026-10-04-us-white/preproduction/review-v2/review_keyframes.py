import argparse
import base64
import datetime
import hashlib
import json
import pathlib
import re
import signal
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent
SETTINGS = pathlib.Path.home() / ".qoder-cn/settings.json"
ENDPOINT = "https://mmu.vod-qcloud.com/v1/chat/completions"
MODEL = "gemini-3.8-flash"
PROMPT = """Inspect the three provided generated storyboard keyframes independently of their labels. Return concise JSON only. For each image give id, actual_observation, visible_text (transcribe any actual text; empty array if none), logos_or_brands, appliances_or_product_devices, hands_anatomy_issues, physical_action_issues, crop_or_border_issues, and draft_suitability (usable_for_timing_preview / revise). Finally compare actor clothing/skin/hands, lighting, palette and kitchen/set consistency across the three; list contradictions or unknowns. Expected shot roles are S01 an uncapped bottle pouring leftover liquid into a sink, S06 returning a grey hand towel, S07 opening a plain notebook at an adjacent table. Verify rather than repeat those expectations. No children, visible face, branded appliances, fake product, promotional text or bottle washer should be present. Do not infer copyright clearance or factual product claims. Static keyframes cannot verify action completion or motion continuity. Main question: can these pictures serve as labelled still-frame previsualization, not a finished video? Report only visible observations and bounded findings, no private reasoning."""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write_once(path, value):
    with path.open("x") as output:
        json.dump(value, output, ensure_ascii=False, indent=2)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("redirect_blocked")


def deadline(*_):
    raise TimeoutError("total_deadline")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--send-once", action="store_true")
    args = parser.parse_args()
    if args.check == args.send_once:
        raise ValueError("choose_one_mode")
    preflight = ROOT / "keyframe-review-preflight.json"
    reservation = ROOT / "keyframe-review-reservation.json"
    result_path = ROOT / "keyframe-review-receipt.json"
    if reservation.exists() or result_path.exists():
        raise ValueError("already_reserved_no_retry")
    manifest = json.loads((ROOT / "keyframes-manifest.json").read_bytes())
    content = [{"type": "text", "text": PROMPT}]
    for item in manifest["keyframes"]:
        data = (ROOT / item["file"]).read_bytes()
        if sha(data) != item["sha256"]:
            raise ValueError("keyframe_changed")
        content.extend([
            {"type": "text", "text": item["shot_id"]},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(data).decode()}},
        ])
    body = json.dumps({"model": MODEL, "messages": [{"role": "user", "content": content}], "max_tokens": 2500, "stream": False}, separators=(",", ":")).encode()
    if len(body) > 1500000:
        raise ValueError("request_too_large")
    binding = {"manifest_sha256": sha((ROOT / "keyframes-manifest.json").read_bytes()), "request_bytes": len(body), "request_sha256": sha(body), "runner_sha256": sha(pathlib.Path(__file__).read_bytes())}
    if args.check:
        with patch.object(socket, "socket", side_effect=PermissionError("network_forbidden")):
            try:
                socket.socket()
            except PermissionError:
                binding["offline_socket_denied"] = True
            else:
                raise RuntimeError("network_guard_failed")
        write_once(preflight, binding)
        print(json.dumps(binding, indent=2))
        return
    prior = json.loads(preflight.read_bytes())
    if any(prior.get(k) != value for k, value in binding.items()) or not prior.get("offline_socket_denied"):
        raise ValueError("preflight_drift")
    settings_bytes = SETTINGS.read_bytes()
    settings = json.loads(settings_bytes)
    providers = [p for p in settings.get("providers", {}).values() if (p.get("baseURL") or p.get("baseUrl") or p.get("base_url") or "").rstrip("/") in (ENDPOINT, ENDPOINT.removesuffix("/chat/completions"))]
    if len(providers) != 1 or providers[0].get("protocol") != "openai" or providers[0].get("authType") != "bearer":
        raise ValueError("provider_mismatch")
    key = providers[0].get("apiKey")
    if not isinstance(key, str) or not key.strip():
        raise ValueError("credential_missing")
    proxy = urllib.request.getproxies().get("https")
    parts = urllib.parse.urlsplit(proxy or "")
    if parts.scheme != "http" or parts.hostname not in {"localhost", "127.0.0.1", "::1"} or not parts.port or parts.username or parts.password:
        raise ValueError("local_proxy_missing")
    receipt = dict(binding, model=MODEL, attempts=0, max_attempts=1, credentials_persisted=False, started_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
    write_once(reservation, receipt)
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(120)
    started = time.monotonic()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"https": proxy}), NoRedirect())
        request = urllib.request.Request(ENDPOINT, data=body, method="POST", headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "Accept": "application/json"})
        receipt.update(attempts=1, billing_state="unknown", status="dispatch_attempted")
        try:
            response = opener.open(request, timeout=100)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            receipt["http_status"] = response.code
            raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError("response_too_large")
        parsed = json.loads(raw)
        if receipt["http_status"] != 200:
            receipt["status"] = "http_rejected"
            receipt["error_type"] = str(parsed.get("error", {}).get("type", "unknown"))[:120]
        else:
            choice = parsed.get("choices", [{}])[0]
            receipt["finish_reason"] = choice.get("finish_reason")
            usage = parsed.get("usage", {})
            receipt["usage"] = {k: usage[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens") if type(usage.get(k)) is int}
            text = choice.get("message", {}).get("content")
            if isinstance(text, str) and text.strip():
                safe = re.sub(r"https?://[^\s\"<>]+", "[URL]", text.replace(key, "[REDACTED]"))
                receipt["answer"] = safe[:16000]
                receipt["status"] = "received_unreviewed"
            else:
                receipt["status"] = "empty_content"
    except Exception as error:
        receipt.update(status="transport_or_response_failure", error_type=type(error).__name__)
    finally:
        signal.alarm(0)
        receipt["elapsed_seconds"] = round(time.monotonic() - started, 3)
        receipt["settings_unchanged"] = sha(SETTINGS.read_bytes()) == sha(settings_bytes)
        write_once(result_path, receipt)
        print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
