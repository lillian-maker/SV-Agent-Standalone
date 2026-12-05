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

sys.path.insert(0, "/tmp/mmu-native-media-qksna7kd")
import send

ROOT = pathlib.Path(__file__).resolve().parent
CASES = {
    "image": {
        "files": [("original S01", "../S01-keyframe-v2.jpg", "image"), ("edited S01", "S01-corrected-keyframe.png", "image"), ("unchanged S06 material reference", "../S06-keyframe.jpg", "image")],
        "prompt": "Compare original S01, edited S01 and the unchanged S06 reference. Only the grey countertop around the S01 metal sink was intended to become pale oak matching S06. Independently determine: countertop material and colour now consistent; bottle still uncapped with separate nipple/collar; hand, bottle and sink geometry preserved; new unwanted text, face, child, appliance or other prop; original corner AI/provenance marking preserved, lost, changed or unreadable. Return JSON with actual_changes, countertop_matches_reference (boolean), open_bottle_preserved (boolean), pose_and_geometry_preserved (boolean), provenance_marking_state (preserved/lost/changed/unreadable), remaining_defects (array), suitable_for_corrected_video_input (boolean), limitations. Do not approve based only on the requested edit, and do not recommend removing any watermark."
    },
    "S07": {
        "files": [("previous notebook clip", "../vod-v1/S07-generated.mp4", "video"), ("revised notebook clip", "S07-corrected.mp4", "video")],
        "prompt": "Watch both complete 5-second notebook clips. The previous version was reported to have finger-paper fusion near 1-2 seconds. Compare the actual contact edges, finger anatomy, page continuity, whether exactly one sheet turns and the hand releases it, and any static hold, new cabinet drift or malformed markings in the revised clip. Do not presume revision improved anything. Return JSON with previous_defects, revised_action_description, revised_defects (timestamp and severity), original_action_preserved (boolean), improvement_state (improved/unchanged/worse/uncertain), requires_revision (boolean), usable_for_partial_preview (boolean), continuous_usable_range_seconds, provenance_marks_preserved (boolean or null), limitations. Do not recommend removal or cropping of AI-origin marks. No product or efficacy claims."
    },
    "S01": {
        "files": [("previous pouring clip", "../vod-v1/S01-generated.mp4", "video"), ("revised pouring clip", "S01-corrected.mp4", "video"), ("unchanged S06 reference", "../S06-keyframe.jpg", "image")],
        "prompt": "Watch both full pouring clips and compare the new one to the unchanged S06 kitchen reference. Verify that pale oak now surrounds the metal sink, that the bottle stays uncapped, a continuous milk stream visibly exits the OPEN bottle mouth into the sink, and the separate nipple/collar remain separate. Compare hand anatomy, fluid motion, countertop/sink/faucet stability and AI-origin markings, without assuming improvement. Return JSON with observed_countertop, countertop_matches_S06 (boolean), pouring_completed (boolean), bottle_remains_open (boolean), motion_defects (timestamp and severity), improvement_state (improved/unchanged/worse/uncertain), requires_revision (boolean), usable_for_partial_preview (boolean), continuous_two_second_range, provenance_marks_preserved (boolean or null), limitations. Do not remove or recommend removing source marks. No efficacy or safety guarantees."
    },
    "final": {
        "files": [("assembled correction preview", "../motion-v3/motion-preview-v3.mp4", "video")],
        "prompt": "Inspect the full revised 30-second partial preview including sound. Return JSON with observed_sections (shot id, approximate time range, motion/placeholder), motion_seconds, placeholder_seconds, speech_present, music_present, disclosure_clear, original_ai_marks_visible, countertop_continuity_S01_S06 (consistent/inconsistent/uncertain), S07_finger_page_quality, other_visible_defects (including clipped labels), suitable_for_partial_preview (boolean), and limitations. Verify actual content rather than reading the note labels as evidence. No completed-product or commercial-approval claim. Do not recommend removing AI-origin marks."
    }
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=CASES)
    parser.add_argument("mode", choices=("check", "send"))
    args = parser.parse_args()
    spec = CASES[args.case]
    preflight = ROOT / f"{args.case}-review-preflight.json"
    reservation = ROOT / f"{args.case}-review-reservation.json"
    terminal = ROOT / f"{args.case}-review.json"
    if reservation.exists() or terminal.exists():
        raise ValueError("already_attempted_no_retry")
    content = [{"type": "text", "text": spec["prompt"] + " Only visible/audible evidence, explicit uncertainty, no private reasoning."}]
    sources = []
    for label, relative, kind in spec["files"]:
        path = (ROOT / relative).resolve()
        if not path.is_relative_to(ROOT.parent.resolve()):
            raise ValueError("source_outside_scope")
        raw = path.read_bytes()
        sources.append({"label": label, "path": relative, "sha256": sha(raw), "kind": kind})
        if kind == "image":
            with Image.open(io.BytesIO(raw)) as image:
                image = image.convert("RGB")
                image.thumbnail((1600, 1600))
                buffer = io.BytesIO()
                image.save(buffer, format="JPEG", quality=90)
                data = buffer.getvalue()
            block = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(data).decode()}}
        else:
            block = {"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + base64.b64encode(raw).decode()}}
        content.extend([{"type": "text", "text": label}, block])
    body = json.dumps({"model": "gemini-3.8-flash", "messages": [{"role": "user", "content": content}], "stream": False, "max_tokens": 2800}, separators=(",", ":")).encode()
    if len(body) > 40000000:
        raise ValueError("request_too_large")
    binding = {"case": args.case, "sources": sources, "request_bytes": len(body), "request_sha256": sha(body), "runner_sha256": sha(pathlib.Path(__file__).read_bytes())}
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
    old = json.loads(preflight.read_bytes())
    if not old.get("socket_denied") or any(old.get(k) != v for k, v in binding.items()):
        raise ValueError("preflight_drift")
    key, proxy, before = send.credential()
    receipt = dict(binding, attempts=0, model="gemini-3.8-flash", credentials_persisted=False)
    send.save_new(reservation, receipt)
    signal.signal(signal.SIGALRM, send.deadline)
    signal.alarm(180)
    started = time.monotonic()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"https": proxy}), send.NoRedirect())
        request = urllib.request.Request(send.ENDPOINT, data=body, method="POST", headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "Accept": "application/json"})
        receipt.update(attempts=1, billing_state="unknown", state="dispatch_attempted")
        try:
            response = opener.open(request, timeout=150)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            receipt["http_status"] = response.code
            raw = response.read(131073)
        if len(raw) > 131072:
            raise ValueError("response_too_large")
        result = json.loads(raw)
        if receipt["http_status"] != 200:
            receipt.update(state="http_rejected", error=send.sanitize(json.dumps(result.get("error", {})), key))
        else:
            choice = result["choices"][0]
            receipt["finish_reason"] = choice.get("finish_reason")
            receipt["usage"] = {k:v for k,v in result.get("usage", {}).items() if k in ("prompt_tokens", "completion_tokens", "total_tokens") and type(v) is int}
            text = choice.get("message", {}).get("content")
            if not isinstance(text, str) or not text.strip():
                receipt["state"] = "empty_answer"
            else:
                safe = text.replace(key, "[REDACTED]")
                receipt["answer"] = re.sub(r"https?://[^\s\"<>]+", "[URL]", safe)[:24000]
                receipt["state"] = "received_unreviewed"
    except Exception as error:
        receipt.update(state="failed", error_type=type(error).__name__)
    finally:
        signal.alarm(0)
        receipt["elapsed_seconds"] = round(time.monotonic()-started, 3)
        receipt["settings_unchanged"] = sha(send.SETTINGS.read_bytes()) == before
        send.save_new(terminal, receipt)
        print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
