import base64
import hashlib
import io
import json
import pathlib
import sys

from PIL import Image

HERE = pathlib.Path(__file__).resolve().parent
SOURCE = HERE.parent
sys.path.insert(0, str(SOURCE))
import review_official as review

PROMPT = """Inspect these labelled original official product frames and manual pages individually. Do not assume time labels or earlier video analysis are correct. Return JSON in concise Chinese with:
frames: one per ID, actual_visible_content, readable_text, exact_components_visible, suitability_for_hardware_reference, limitations.
coverage: best refs for exterior, open lower rack, upper rack and loading, water tank, external drain hose, actual rear drain port, detergent placement, control panel, lid/handle. Use null when not actually visible.
identity_consistency: compare W00 (exact White SKU's official featured image) with video stills and manual diagrams; what matches, what differs, whether any differences are just viewing angle versus genuinely uncertain. Do NOT assume exact video SKU from branding. W08 is a composite promotional image; separate its actual hardware subimage from schematic or unsupported marketing assertions.
critical_corrections: Does 24-27 seconds actually depict detergent placement, or only controls? Is a rear port actually visible or only a hose route? Manual M10 explains where a tablet goes but may not show a dedicated dosing compartment; do not invent one. Document exact source IDs instead of assuming functional names.
ready_as_identity_reference versus ready_as_generation_input: classify separately; no source-use license has been supplied. Do not approve commercial reuse or promote captions/diagrams to product efficacy facts. No private reasoning; maximum 6500 tokens."""


def payload(kind):
    gallery = json.loads((SOURCE / "download-manifest.json").read_bytes())["assets"]
    details = json.loads((SOURCE / "detail-extracts-manifest.json").read_bytes())["assets"]
    chosen = {"W00", "W08", "V02", "V03", "V04", "V05", "V06", "V07", "V08", "V09", "V10", "V11", "V12", "M06", "M08", "M10"}
    rows = [a for a in gallery + details if a["id"] in chosen]
    assert len(rows) == 16
    content = [{"type": "text", "text": PROMPT}]
    refs = []
    for asset in rows:
        data = (SOURCE / asset["file"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == asset["sha256"]
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGB")
            im.thumbnail((1800, 1800))
            buffer = io.BytesIO()
            im.save(buffer, format="JPEG", quality=90)
            sent = buffer.getvalue()
        label = asset["id"]
        if "time_s" in asset:
            label += " video t=" + str(asset["time_s"]) + " seconds"
        if "pdf_page" in asset:
            label += " actual PDF page " + str(asset["pdf_page"])
        refs.append({"id": asset["id"], "original_sha256": asset["sha256"], "sent_sha256": hashlib.sha256(sent).hexdigest()})
        content.extend([{"type": "text", "text": label}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(sent).decode()}}])
    body = json.dumps({"model": "gemini-3.8-flash", "messages": [{"role": "user", "content": content}], "stream": False, "max_tokens": 6500}, separators=(",", ":")).encode()
    assert len(body) < 12000000
    return body, {"sources": refs, "request_sha256": hashlib.sha256(body).hexdigest(), "request_bytes": len(body), "runner_sha256": hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()}


review.ROOT = HERE
review.payload = payload
if __name__ == "__main__":
    review.main()
