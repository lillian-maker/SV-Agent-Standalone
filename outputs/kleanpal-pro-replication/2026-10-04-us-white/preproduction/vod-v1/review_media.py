import argparse
import base64
import hashlib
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

sys.path.insert(0, "/tmp/mmu-native-media-qksna7kd")
import send

ROOT = pathlib.Path(__file__).resolve().parent
PROMPTS = {
    "S06": "Expected target is returning a grey towel to a cabinet rail. Independently identify actual action, whether the hand releases the towel and cloth settles under gravity, any cloth/hand morphing, countertop or fixture drift, text or brand markings, and exact usable time range within the 5-second video. The source is an original AI keyframe. No product appliance should appear.",
    "S07": "Expected target is finishing one notebook page turn then resting the hand. Independently identify actual action, whether one coherent page turns, any finger/page morphing, table or shirt drift, text or AI-origin markings, and exact usable time range within the 5-second video. No product appliance should appear.",
    "S01": "Expected target is tilting an UNCAPPED clear feeding bottle and pouring leftover milk through its OPEN MOUTH into a sink, then stopping. Independently identify actual action, whether milk really leaves the bottle and enters the sink, any cap/nipple attached, gravity and liquid behavior, hand or bottle morphing, and a continuous 2-second usable time range within the 5-second video. No product appliance should appear.",
    "music": "Listen to this original locally synthesized 30-second instrumental bed. Independently identify any speech or singing, clipping/clicks/abrupt ending or silence problems, basic sonic character, and whether it is usable as low-key background for an ordinary domestic routine. It need not sound like a real piano. Do not claim artistic uniqueness or copyright clearance.",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("label", choices=tuple(PROMPTS))
    parser.add_argument("mode", choices=("check", "send"))
    args = parser.parse_args()
    label = args.label
    asset = ROOT / ("original-evening-bed.wav" if label == "music" else f"{label}-generated.mp4")
    media = asset.read_bytes()
    encoded = base64.b64encode(media).decode()
    part = {"type": "input_audio", "input_audio": {"data": encoded, "format": "wav"}} if label == "music" else {"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + encoded}}
    prompt = "Inspect the entire attached media directly, not just its label. " + PROMPTS[label] + " Return concise JSON only with actual_observations, action_completed, defects (with approximate timestamps), visible_text, audio_observation, usable_for_partial_preview, usable_time_range_seconds, requires_revision, and limitations. Success requires natural continuous motion for video, not just encoded static frames. Report uncertainty. No private reasoning. Do not infer commercial permission, real person identity, or product efficacy."
    body = json.dumps({"model": "gemini-3.8-flash", "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, part]}], "stream": False, "max_tokens": 2400}, separators=(",", ":")).encode()
    if len(body) > 25000000:
        raise ValueError("review_size_limit")
    binding = {"asset": asset.name, "asset_sha256": sha(media), "request_sha256": sha(body), "request_bytes": len(body), "model": "gemini-3.8-flash", "max_tokens": 2400}
    preflight = ROOT / f"{label}-review-preflight.json"
    reservation = ROOT / f"{label}-review-reservation.json"
    terminal = ROOT / f"{label}-review-receipt.json"
    if reservation.exists() or terminal.exists():
        raise ValueError("already_attempted_no_retry")
    if args.mode == "check":
        with patch.object(socket, "socket", side_effect=PermissionError("offline_only")):
            try:
                socket.socket()
            except PermissionError:
                binding["socket_denied"] = True
        send.save_new(preflight, binding)
        print(json.dumps(binding, indent=2))
        return
    old = json.loads(preflight.read_bytes())
    if any(old.get(k) != value for k, value in binding.items()) or old.get("socket_denied") is not True:
        raise ValueError("preflight_changed")
    key, proxy, before = send.credential()
    receipt = dict(binding, attempts=0, credentials_persisted=False)
    send.save_new(reservation, receipt)
    signal.signal(signal.SIGALRM, send.deadline)
    signal.alarm(180)
    started = time.monotonic()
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
            raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError("response_size_limit")
        result = json.loads(raw)
        if receipt["http_status"] != 200:
            receipt["state"] = "rejected"
            receipt["error"] = send.sanitize(json.dumps(result.get("error", {})), key)
        else:
            choice = result.get("choices", [{}])[0]
            receipt["finish_reason"] = choice.get("finish_reason")
            usage = result.get("usage", {})
            receipt["usage"] = {k: usage[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens") if type(usage.get(k)) is int}
            content = choice.get("message", {}).get("content")
            receipt["state"] = "received_unreviewed"
            if isinstance(content, str):
                receipt["answer"] = send.sanitize(content, key)
            else:
                receipt["state"] = "empty_content"
    except Exception as error:
        receipt.update(state="review_failed", error_type=type(error).__name__)
    finally:
        signal.alarm(0)
        receipt["elapsed_seconds"] = round(time.monotonic()-started, 3)
        receipt["settings_unchanged"] = sha(send.SETTINGS.read_bytes()) == before
        send.save_new(terminal, receipt)
        print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
