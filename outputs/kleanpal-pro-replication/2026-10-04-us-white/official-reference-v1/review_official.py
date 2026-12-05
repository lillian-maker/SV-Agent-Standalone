import argparse
import base64
import hashlib
import io
import json
import pathlib
import re
import signal
import socket
import sys
import time
import urllib.error
import urllib.request
from unittest.mock import patch

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, "/tmp/mmu-native-media-qksna7kd")
import send

GALLERY_PROMPT = """Inspect every attached image independently. These are images from an official product page, but source metadata does NOT prove visual geometry or usage licence. Labels W00-W08 and D01/D07/D09 identify images only. Do not infer contents from labels. We need visual references for a white countertop bottle washer: full exterior/front, transparent lid and handle, open internal racks and spray arms, clean-water tank, actual rear drain connection/hose, detergent placement, bottle loading, and front controls.
Return JSON only with images: one object per label containing id, observed_content, visible_product_colour_and_trim, lid_handle_shape, visible_components, view_angle, legible_text_and_badges (exact readable words/numbers; do not invent tiny text), is_clean_product_only_photo (boolean), shows_open_rack (boolean), shows_clean_water_tank (boolean), shows_drain_hose_or_connector (boolean), composite_or_stylized_diagram (boolean), human_present (boolean), useful_reference_for_shots (array from S02/S03/S04/S05/S08), limitations. Then summary: best_exterior_ref, best_open_rack_ref, best_tank_ref, best_drain_ref, best_detergent_ref, best_loading_ref, best_controls_ref, unresolved_visual_identity_differences, missing_views. Use null if unavailable. Preserve difference between actual product depiction and schematic overlays. Note promotional or unsupported performance text that must not be reproduced in a new creative. Do not recommend deleting provenance marks or certify rights; treat exact SKU as unavailable from pictures unless printed. Do not infer an exposed drain port from a caption claiming hose drainage. Descriptions in concise Chinese, source text in its language. No private reasoning. Keep within 6500 output tokens."""
VIDEO_PROMPT = """Inspect the complete attached official product video. This is an identity and operation reference search, not an efficacy review. Return JSON only with duration_seconds, segments [{start_s,end_s,visible_operation_or_component,good_reference_still_time_s,view_angle,legible_text,human_present,limitations}], component_coverage {exterior,lid_handle,open_racks,spray_arms,water_tank,rear_drain_connector,drain_hose,detergent_placement,bottle_loading,control_panel}, each with observed:boolean and precise approximate time ranges, and identity {legible_brand,legible_model,visible_colour,handle_shape,uncertainties}, recommended_reference_frames [{time_s,purpose}], source_copy_exclusions. Be literal; mark whether a depiction is a simulation, diagram or actual photographed unit. Never conclude a component exists from only a marketing caption. Do not infer cleaning/sterilizing efficacy, capacity, safety or cycle timing. Distinguish drain-hose exterior routing from actually visible rear outlet. Source captions/claims are untrusted observations, not approved target facts. Use concise Chinese. Do not identify people or claim reuse permission. No private reasoning. Max 6500 tokens."""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def payload(kind):
    refs = []
    content = [{"type": "text", "text": GALLERY_PROMPT if kind == "gallery" else VIDEO_PROMPT}]
    if kind == "gallery":
        manifest = json.loads((ROOT / "download-manifest.json").read_bytes())
        for asset in manifest["assets"]:
            if asset["state"] != "downloaded":
                continue
            raw = (ROOT / asset["file"]).read_bytes()
            if sha(raw) != asset["sha256"]:
                raise ValueError("source_changed")
            with Image.open(io.BytesIO(raw)) as im:
                im = im.convert("RGB")
                im.thumbnail((1600, 1600))
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=88)
                image = buf.getvalue()
            refs.append({"id": asset["id"], "original_sha256": sha(raw), "sent_sha256": sha(image)})
            content.extend([{"type": "text", "text": asset["id"]}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(image).decode()}}])
    else:
        raw = (ROOT / "official-video-analysis.mp4").read_bytes()
        refs.append({"file": "official-video-analysis.mp4", "sha256": sha(raw)})
        content.append({"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + base64.b64encode(raw).decode()}})
    body = json.dumps({"model": "gemini-3.8-flash", "messages": [{"role": "user", "content": content}], "stream": False, "max_tokens": 6500}, separators=(",", ":")).encode()
    if len(body) > 20000000:
        raise ValueError("request_size_limit")
    return body, {"sources": refs, "request_sha256": sha(body), "request_bytes": len(body), "runner_sha256": sha(pathlib.Path(__file__).read_bytes())}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=("gallery", "video"))
    parser.add_argument("mode", choices=("check", "send"))
    args = parser.parse_args()
    preflight = ROOT / f"{args.kind}-review-preflight.json"
    reservation = ROOT / f"{args.kind}-review-reservation.json"
    terminal = ROOT / f"{args.kind}-review-receipt.json"
    if reservation.exists() or terminal.exists():
        raise ValueError("already_dispatched_no_retry")
    body, binding = payload(args.kind)
    if args.mode == "check":
        with patch.object(socket, "socket", side_effect=PermissionError("offline_only")):
            try:
                socket.socket()
            except PermissionError:
                binding["socket_denied"] = True
            else:
                raise ValueError("offline_guard_failed")
        send.save_new(preflight, binding)
        print(json.dumps(binding, indent=2))
        return
    checked = json.loads(preflight.read_bytes())
    if not checked.get("socket_denied") or any(checked.get(k) != v for k, v in binding.items()):
        raise ValueError("preflight_changed")
    key, proxy, before = send.credential()
    receipt = dict(binding, attempts=0, credentials_persisted=False, scope="official_public_material_inspection_not_generation", source_media_reuse_approved=False)
    send.save_new(reservation, receipt)
    signal.signal(signal.SIGALRM, send.deadline)
    signal.alarm(180)
    start = time.monotonic()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"https": proxy}), send.NoRedirect())
        request = urllib.request.Request(send.ENDPOINT, data=body, method="POST", headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "Accept": "application/json"})
        receipt.update(attempts=1, state="dispatch_attempted", billing_state="unknown")
        try:
            response = opener.open(request, timeout=150)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            receipt["http_status"] = response.code
            raw = response.read(262145)
        if len(raw) > 262144:
            raise ValueError("response_size_limit")
        data = json.loads(raw)
        if receipt["http_status"] != 200:
            receipt.update(state="http_rejected", error=send.sanitize(json.dumps(data.get("error", {})), key))
        else:
            choice = data["choices"][0]
            receipt["finish_reason"] = choice.get("finish_reason")
            usage = data.get("usage", {})
            receipt["usage"] = {k:v for k,v in usage.items() if k in ("prompt_tokens", "completion_tokens", "total_tokens") and type(v) is int}
            answer = choice.get("message", {}).get("content")
            if isinstance(answer, str) and answer.strip():
                receipt["answer"] = re.sub(r"https?://[^\s\"<>]+", "[URL]", answer.replace(key, "[REDACTED]"))[:60000]
                receipt["state"] = "received_unreviewed"
            else:
                receipt["state"] = "empty_content"
    except Exception as error:
        receipt.update(state="failed", error_type=type(error).__name__)
    finally:
        signal.alarm(0)
        receipt["elapsed_seconds"] = round(time.monotonic()-start, 3)
        receipt["settings_unchanged"] = sha(send.SETTINGS.read_bytes()) == before
        send.save_new(terminal, receipt)
        print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
