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

PROMPT = """Inspect these original manufacturer video frames and manual diagrams, not model-generated candidates. Return concise JSON with tablet_release {clearly_visible:boolean, evidence_frame_names, hand_above_which_part, actual_final_contact_surface:string|null, can_locate_safe_precise_landing_from_these_images:boolean, limitations}, startup {play_pause_location, screen_before, screen_after, illuminated_numbers_exact_or_unreadable, evidence_frame_names, supports_actual_cycle_start:boolean, limitations}. The six frames are at original video times 25.6,26.0,26.4,26.8,27.2,27.6 seconds. M10 is manufacturer tablet instruction; M06 labels actual buttons. Distinguish a hand holding a white tablet from a fingertip and distinguish upper basket mesh from rotating spray arm hub. If landing is hidden do NOT invent it. Do not claim a complete washing cycle or efficacy. Preserve exact visible facts, not chain-of-thought. Keep answer under 600 words; no long background commentary."""


def make_request(shot, kind):
    content = [{"type": "text", "text": PROMPT}]
    refs = []
    paths = sorted(ROOT.glob("source-*.jpg"))
    paths = [p for p in paths if p.name != "source-actions-sheet.jpg"]
    paths += [WORK / "official-reference-v1/M10-manual-page.png", WORK / "official-reference-v1/M06-manual-page.png"]
    assert len(paths) == 8
    for path in paths:
        raw = path.read_bytes()
        with Image.open(io.BytesIO(raw)) as im:
            im = im.convert("RGB")
            im.thumbnail((1800, 1800))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=94)
        refs.append({"file": str(path.relative_to(WORK)), "sha256": hashlib.sha256(raw).hexdigest()})
        content.extend([{"type": "text", "text": path.name}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()}}])
    body = json.dumps({"model": "gpt-6-astra", "messages": [{"role": "user", "content": content}], "max_tokens": 2400, "stream": False}, separators=(",", ":")).encode()
    return body, {"shot": shot, "kind": kind, "model": "gpt-6-astra", "sources": refs, "request_bytes": len(body), "request_sha256": hashlib.sha256(body).hexdigest(), "runner_sha256": hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()}

runner.ROOT = ROOT
runner.FOCUS = {"source-audit": ""}
runner.make_request = make_request
if __name__ == "__main__":
    runner.main()
