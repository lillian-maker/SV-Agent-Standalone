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
import review_product as transport

CRITERIA = {
    "S02": "Only a removable clean-water tank should stand separately in a sink; the main machine must not be confused with it. One coherent hand on the faucet lever; tank rim, shape and marks match the official tank. In video, water must visibly move from faucet into the tank with ripples; no appearing/disappearing hands, object changes or frozen stream. Filling detached tank is the disclosed framing change, not a defect.",
    "S03": "Verify the actual basket is seated on its normal supports, one tablet, one hand above the bottle compartment, no invented drawer or floating basket. Exact landing is NOT known from source; do not approve placing the tablet on a rotating hub or invent a floor landing. In video require a real brief release into the compartment, even if the rim occludes final landing. Count visible bottles and their state: the NEXT shot is lower bottle loading with one seated bottle and another being added, so a full basket already containing several bottles is a continuity issue that must be listed separately, not waved away. Do not require a complete hidden trajectory that the source does not show.",
    "S05": "Verify the lower central Start/Pause play/pause symbol against official physical panel and manual number 2. Judge original relative positions, not verbal descriptions of central location alone. No fake shifted controls or corrupted digits. One coherent dry fingertip aims at the play/pause area. Main cover already closed: no closure animation is required for this revised insert. In video a visibly continuous light contact and withdrawal is required. Unlit display means power/cycle activation is NOT established: record it even if the tap is correct, and do not equate touch with successful startup."
}


def make_request(shot, kind):
    plan = json.loads((ROOT / "product-plan.json").read_bytes())
    candidate = ROOT / (shot + ("-keyframe.png" if kind == "image" else "-generated.mp4"))
    refs = plan["images"][shot]["references"]
    content = [{"type": "text", "text": "Inspect the candidate directly, THEN compare original reference images. Do not infer success from the requested change or from labels. " + CRITERIA[shot] + " Return compact JSON only with actual_observation, geometry_match (boolean), physical_plausibility (boolean), target_position_clear (boolean), actual_motion_and_release (boolean or null for still), visible_text, new_claims_or_source_captions (array), severe_defects (array), minor_defects (array), continuity_limits (array), requires_revision (boolean), usable_for_limited_review (boolean), usable_range_seconds (array or null), activation_or_hidden_landing_proven (boolean), limitations. Bound conclusions to visible surfaces. Separate still composition from dynamic execution. Report severe defects even if other fields say usable. Do not judge copyright or permissions. No private reasoning. Keep under 1700 tokens."}]
    sources = []
    def add(label, path, mode):
        raw = path.read_bytes()
        sources.append({"label": label, "relative_path": str(path.relative_to(WORK)), "sha256": hashlib.sha256(raw).hexdigest()})
        content.append({"type": "text", "text": label})
        if mode == "image":
            with Image.open(io.BytesIO(raw)) as image:
                image = image.convert("RGB")
                image.thumbnail((1600, 1600))
                buffer = io.BytesIO()
                image.save(buffer, "JPEG", quality=92)
            part = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()}}
        else:
            part = {"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + base64.b64encode(raw).decode()}}
        content.append(part)
    add("Candidate " + shot, candidate, kind)
    for i, relative in enumerate(refs):
        path = (ROOT / relative).resolve()
        if not path.is_relative_to(WORK.resolve()):
            raise ValueError("reference_outside_workflow")
        add("Reference " + str(i + 1) + " " + path.name, path, "image")
    body = json.dumps({"model": "gemini-3.8-flash", "messages": [{"role": "user", "content": content}], "max_tokens": 2200, "stream": False}, separators=(",", ":")).encode()
    if len(body) > 20000000:
        raise ValueError("request_size_limit")
    return body, {"shot": shot, "kind": kind, "sources": sources, "request_sha256": hashlib.sha256(body).hexdigest(), "request_bytes": len(body), "runner_sha256": hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()}

transport.ROOT = ROOT
transport.FOCUS = CRITERIA
transport.make_request = make_request
if __name__ == "__main__":
    transport.main()
