import argparse
import base64
import hashlib
import io
import json
import pathlib
import signal
import socket
import sys
import time
import urllib.request
from unittest.mock import patch

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent
WORK = ROOT.parent
sys.path.insert(0, str(WORK / "preproduction/vod-v1"))
import vod_shot as vod


def sha(data):
    return hashlib.sha256(data).hexdigest()


def facts_now():
    saved = json.loads((ROOT / "current-fact-readback.json").read_bytes())
    board = json.loads((WORK / "storyboard-silent-v1.json").read_bytes())
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open("http://127.0.0.1:8000/api/v1/products/" + saved["product_id"], timeout=10) as response:
        current = json.load(response)
    if current["snapshot"] != saved["snapshot"]:
        raise ValueError("snapshot_changed")
    old = {fact["id"]: fact for fact in saved["facts"]}
    facts = {fact["id"]: fact for fact in current["facts"]}
    for fid in board["fact_policy"]["selected_fact_ids"]:
        if facts.get(fid) != old[fid] or facts[fid]["status"] not in ("confirmed", "locked"):
            raise ValueError("selected_fact_changed")
    return current["snapshot"]["canonical_digest"]


def build(job):
    shot, kind = job.split("-")
    plan_bytes = (ROOT / "product-plan.json").read_bytes()
    plan = json.loads(plan_bytes)
    mode = "images" if kind == "image" else "videos"
    spec = plan[mode][shot]
    references = spec["references"] if kind == "image" else [shot + "-keyframe.png"]
    if shot != "S08" or kind == "video":
        acceptance_name = shot if kind == "video" else "S08"
        accepted = json.loads((ROOT / f"{acceptance_name}-image-acceptance.json").read_bytes())
        expected_image = ROOT / f"{acceptance_name}-keyframe.png"
        if not accepted["usable_as_local_sample_input"] or accepted["image_sha256"] != sha(expected_image.read_bytes()):
            raise ValueError("keyframe_not_accepted")
    inputs, refs = [], []
    for relative in references:
        path = (ROOT / relative).resolve()
        if not path.is_relative_to(WORK.resolve()):
            raise ValueError("source_outside_workflow")
        raw = path.read_bytes()
        with Image.open(io.BytesIO(raw)) as im:
            im = im.convert("RGB")
            im.thumbnail((1800, 1800))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=94)
            data = buf.getvalue()
        item = {"Type": "Base64", "Base64": base64.b64encode(data).decode()}
        if kind == "video":
            item.update(Category="Image", Usage="FirstFrame")
        inputs.append(item)
        refs.append({"path": relative, "source_sha256": sha(raw), "sent_sha256": sha(data), "sent_bytes": len(data)})
    model = plan["image_model" if kind == "image" else "video_model"]
    output = plan["image_output" if kind == "image" else "video_output"]
    payload = {"ModelName": model["name"], "ModelVersion": model["version"], "FileInfos": inputs,
               "Prompt": spec["prompt"], "OutputConfig": output,
               "SessionId": "kleanpal-repair7-" + job.lower()}
    if kind == "video":
        payload["Seed"] = spec["seed"]
        payload["EnhancePrompt"] = "Disabled"
    binding = {"job": job, "sources": refs, "model": model, "output": output,
               "plan_sha256": sha(plan_bytes), "source_use_record_sha256": sha((ROOT / "source-use-record.json").read_bytes()),
               "runner_sha256": sha(pathlib.Path(__file__).read_bytes()),
               "payload_without_account_sha256": sha(json.dumps(payload, separators=(",", ":")).encode())}
    if sum(item["sent_bytes"] for item in refs) > 7000000:
        raise ValueError("reference_size_limit")
    return kind, payload, binding


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=[s + "-" + k for s in ("S02", "S03", "S04", "S05", "S08") for k in ("image", "video")])
    parser.add_argument("mode", choices=("check", "create", "wait"))
    args = parser.parse_args()
    kind, payload, binding = build(args.job)
    preflight = ROOT / (args.job + "-preflight.json")
    reservation = ROOT / (args.job + "-reservation.json")
    created_path = ROOT / (args.job + "-create.json")
    terminal = ROOT / (args.job + "-terminal.json")
    if args.mode == "check":
        with patch.object(socket, "socket", side_effect=PermissionError("offline_only")):
            try:
                socket.socket()
            except PermissionError:
                binding["socket_denied"] = True
            else:
                raise ValueError("guard_failed")
        vod.write_once(preflight, binding)
        print(json.dumps(binding, indent=2))
        return
    frozen = json.loads(preflight.read_bytes())
    if not frozen.get("socket_denied") or any(frozen.get(k) != v for k, v in binding.items()):
        raise ValueError("preflight_drift")
    if args.mode == "create" and (reservation.exists() or created_path.exists()):
        raise ValueError("already_submitted_no_retry")
    if args.mode == "wait" and terminal.exists():
        print(json.dumps(json.loads(terminal.read_bytes()), indent=2))
        return
    if args.mode == "create":
        binding["live_snapshot_digest"] = facts_now()
    auth = vod.credentials()
    opener = urllib.request.build_opener(vod.NoRedirect())
    signal.signal(signal.SIGALRM, vod.deadline)
    action = "CreateAigcImageTask" if kind == "image" else "CreateAigcVideoTask"
    if args.mode == "create":
        payload["SubAppId"] = auth[2]
        receipt = dict(binding, state="reserved", attempts=0, credentials_persisted=False,
                       actual_request_bytes=len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()))
        vod.write_once(reservation, receipt)
        signal.alarm(60)
        try:
            receipt.update(state="dispatch_attempted", attempts=1, billing_state="unknown")
            status, result = vod.invoke(opener, action, payload, auth)
            receipt["http_status"] = status
            if "Error" in result:
                receipt.update(state="rejected", error=vod.safe_error(result["Error"], auth))
            elif isinstance(result.get("TaskId"), str):
                receipt.update(state="task_created", task_id=result["TaskId"], request_id=result.get("RequestId"))
            else:
                receipt["state"] = "unknown_do_not_resubmit"
        except Exception as error:
            receipt.update(state="unknown_do_not_resubmit", error_type=type(error).__name__)
        finally:
            signal.alarm(0)
            vod.write_once(created_path, receipt)
            print(json.dumps({k:v for k,v in receipt.items() if k not in ("task_id", "request_id")}, indent=2))
        return
    created = json.loads(created_path.read_bytes())
    if created["state"] != "task_created":
        raise ValueError("no_created_task")
    field = "AigcImageTask" if kind == "image" else "AigcVideoTask"
    shot = args.job.split("-")[0]
    destination = ROOT / (shot + "-keyframe.png" if kind == "image" else shot + "-generated.mp4")
    signal.alarm(510)
    start = time.monotonic()
    last = {"job": args.job, "state": "pending"}
    try:
        for i in range(48):
            status, result = vod.invoke(opener, "DescribeTaskDetail", {"SubAppId":auth[2], "TaskId":created["task_id"]}, auth)
            if "Error" in result:
                last = {"job":args.job, "state":"query_rejected", "error":vod.safe_error(result["Error"], auth)}
                break
            task = result.get(field) or {}
            last = {"job":args.job, "state":task.get("Status", "unknown"), "error_code":task.get("ErrCode"),
                    "error_code_ext":task.get("ErrCodeExt"), "query_count":i+1,
                    "elapsed_seconds":round(time.monotonic()-start,3), "billing_state":"unknown"}
            with (ROOT / (args.job + "-queries.jsonl")).open("a") as f:
                f.write(json.dumps(last) + "\n")
            if task.get("Status") == "FINISH":
                if task.get("ErrCode") != 0 or task.get("ErrCodeExt") not in (None, "", "SUCCESS"):
                    last.update(state="failed", error=vod.safe_error({"Message":task.get("Message", "")}, auth))
                else:
                    files = task.get("Output", {}).get("FileInfos", [])
                    if len(files) == 1 and isinstance(files[0].get("FileUrl"), str):
                        last["artifact"] = vod.download(files[0]["FileUrl"], destination)
                        last["state"] = "downloaded_pending_review"
                    else:
                        last["state"] = "ambiguous_output"
                vod.write_once(terminal, last)
                break
            if i < 47:
                time.sleep(10)
        print(json.dumps(last, indent=2))
    except Exception as error:
        print(json.dumps({"job":args.job, "state":"query_or_download_interrupted_no_resubmit", "error_type":type(error).__name__}))
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    main()
