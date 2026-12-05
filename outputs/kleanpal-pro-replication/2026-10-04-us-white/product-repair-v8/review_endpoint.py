import argparse
import base64
import hashlib
import io
import json
import pathlib
import sys

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent
WORK = ROOT.parent
sys.path.insert(0, str(WORK / "product-production-v5"))
import review_product as runner

CASES = {
    "endpoint": {
        "model": "gpt-6-astra",
        "sources": [("candidate generated endpoint", "S05-last.png", "image"), ("generated starting pose", "S05-first.png", "image"), ("manufacturer screen after contact", "source-26.8.jpg", "image"), ("manufacturer later illuminated state", "source-27.2.jpg", "image")],
        "prompt": "Inspect the generated endpoint against the starting pose and manufacturer screen photos. Determine whether exactly the SAME hardware remains, without shifted/duplicated buttons, changed text, alternate panel geometry or malformed limb remnants. Transcribe the endpoint's numeric LED readout precisely; identify whether it is in the same physical display window as source, and whether it is actually 0:19 rather than glyph-like noise. It is an illustrated endpoint, not proof any physical machine ran. Return JSON only: endpoint_readout, readout_matches_source (boolean), same_panel_geometry (boolean), printed_labels_preserved (boolean), no_malformed_hand_remnants (boolean), new_graphics_or_provenance_changes (array), defects (array), suitable_as_interpolation_endpoint (boolean), limitations. If any required detail is unreadable mark uncertainty and do not approve by guessing. Keep under 650 words. No private reasoning."
    },
    "motion": {
        "model": "gemini-3.8-flash",
        "sources": [("candidate generated five-second transition", "S05-endpoint-generated.mp4", "video"), ("original manufacturer feedback at 26.8s", "source-26.8.jpg", "image"), ("original manufacturer control at 26.4s", "source-26.4.jpg", "image")],
        "prompt": "Inspect the ENTIRE generated video and compare its hardware with the source photos. Success here means SOURCE-MATCHED DEPICTION, never physical activation proof. Does the fingertip make one coherent contact with the real lower-central triangle/pause symbol and withdraw BEFORE the correct original display area illuminates? Is the illumination limited to exactly 0:19 without transient incorrect digits? Reject moved/duplicated controls, wrong touch target, severe hand deformation, or whole-image dissolve posing as action. A generated illuminated endpoint alone does NOT prove intermediate motion is correct. Return compact JSON only: timed_observations, correct_button_contact (boolean), continuous_hand_motion (boolean), source_matched_feedback_after_contact (boolean), exact_readouts_in_time_order (array), stable_geometry (boolean), defects (array with time and severity), source_marks_preserved_or_unreadable, usable_continuous_four_second_range (array or null), suitable_for_local_reconstruction (boolean), needs_revision (boolean), limitations. Do not expect a washing cycle/cleaning result. Do not label this footage a real device test. Under 750 words. No private reasoning."
    }
}


def make_request(shot, kind):
    spec = CASES[shot]
    content = [{"type": "text", "text": spec["prompt"]}]
    refs = []
    for label, filename, modality in spec["sources"]:
        path = ROOT / filename
        raw = path.read_bytes()
        refs.append({"label": label, "file": filename, "sha256": hashlib.sha256(raw).hexdigest()})
        content.append({"type": "text", "text": label})
        if modality == "image":
            with Image.open(io.BytesIO(raw)) as im:
                im = im.convert("RGB")
                im.thumbnail((1800, 1800))
                buffer = io.BytesIO()
                im.save(buffer, "JPEG", quality=94)
            content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()}})
        else:
            content.append({"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + base64.b64encode(raw).decode()}})
    body = json.dumps({"model": spec["model"], "messages": [{"role": "user", "content": content}], "max_tokens": 2600, "stream": False}, separators=(",", ":")).encode()
    if len(body) > 20000000:
        raise ValueError("request_size_limit")
    return body, {"shot": shot, "kind": kind, "model": spec["model"], "sources": refs, "request_bytes": len(body), "request_sha256": hashlib.sha256(body).hexdigest(), "runner_sha256": hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()}

runner.ROOT = ROOT
runner.FOCUS = CASES
runner.make_request = make_request
if __name__ == "__main__":
    runner.main()
