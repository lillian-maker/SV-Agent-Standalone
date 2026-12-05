import hashlib
import json
import pathlib
import sys

import run_endpoint as runner

ROOT = pathlib.Path(__file__).resolve().parent
ORIGINAL_PREPARE = runner.prepare


def prepare(job):
    if job != "video":
        raise ValueError("video_only_revision")
    plan_path = ROOT / "endpoint-plan.json"
    spec = json.loads(plan_path.read_bytes())["jobs"]["video"]
    spec["references"] = ["S05-first.png", "S05-last-local-labels.png"]
    spec["requires"] = "endframe-labels-acceptance.json"
    original = json.loads(plan_path.read_bytes())
    base = {**original, "jobs": {"video": spec}}
    import io
    import base64
    from PIL import Image
    decision = json.loads((ROOT / spec["requires"]).read_bytes())
    if decision["accepted_for_local_video_input"] is not True:
        raise ValueError("input_not_accepted")
    if decision["image_sha256"] != runner.digest((ROOT / spec["references"][1]).read_bytes()):
        raise ValueError("accepted_image_changed")
    refs, files = [], []
    for index, filename in enumerate(spec["references"]):
        raw = (ROOT / filename).read_bytes()
        with Image.open(io.BytesIO(raw)) as im:
            im = im.convert("RGB")
            im.thumbnail((1800, 1800))
            buffer = io.BytesIO()
            im.save(buffer, "JPEG", quality=94)
        image = buffer.getvalue()
        files.append({"Type": "Base64", "Category": "Image", "Base64": base64.b64encode(image).decode(), "Usage": spec["usage"][index]})
        refs.append({"file": filename, "source_sha256": runner.digest(raw), "sent_sha256": runner.digest(image), "sent_bytes": len(image)})
    payload = {"ModelName": spec["model"], "ModelVersion": spec["version"], "FileInfos": files,
               "Prompt": spec["prompt"], "OutputConfig": spec["output"], "SessionId": "kleanpal-repair8-s05-video-labels",
               "Seed": spec["seed"], "EnhancePrompt": "Disabled"}
    raw_body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    if len(raw_body) > 9000000:
        raise ValueError("payload_limit")
    binding = {"job": job, "plan_sha256": runner.digest(plan_path.read_bytes()), "references": refs,
               "acceptance_sha256": runner.digest((ROOT / spec["requires"]).read_bytes()),
               "payload_without_account_sha256": runner.digest(raw_body), "payload_without_account_bytes": len(raw_body),
               "runner_sha256": runner.digest(pathlib.Path(__file__).read_bytes()),
               "parent_runner_sha256": runner.digest(pathlib.Path(runner.__file__).read_bytes()),
               "scope": "label-restored endpoint revision; image-generation jobs unchanged"}
    return spec, payload, binding

runner.prepare = prepare
if __name__ == "__main__":
    runner.main()
