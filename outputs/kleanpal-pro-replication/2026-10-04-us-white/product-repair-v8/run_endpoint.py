import argparse
import base64
import datetime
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
sys.path.insert(0, str(ROOT.parent / "preproduction/vod-v1"))
import vod_shot as vod
sys.path.insert(0, str(ROOT.parent / "product-repair-v7"))
import run_product as fact_gate
fact_gate.ROOT = ROOT


def digest(data):
    return hashlib.sha256(data).hexdigest()


def prepare(job):
    plan_bytes = (ROOT / "endpoint-plan.json").read_bytes()
    spec = json.loads(plan_bytes)["jobs"][job]
    if spec.get("requires"):
        decision = json.loads((ROOT / spec["requires"]).read_bytes())
        if decision["accepted_for_local_video_input"] is not True or decision["image_sha256"] != digest((ROOT / "S05-last.png").read_bytes()):
            raise ValueError("endpoint_not_accepted")
    refs, files = [], []
    for index, name in enumerate(spec["references"]):
        path = ROOT / name
        if path.resolve().parent != ROOT.resolve():
            raise ValueError("reference_outside_run")
        raw = path.read_bytes()
        with Image.open(io.BytesIO(raw)) as image:
            image = image.convert("RGB")
            image.thumbnail((1800, 1800))
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=94)
        data = buffer.getvalue()
        entry = {"Type": "Base64", "Base64": base64.b64encode(data).decode()}
        if spec["action"] == "CreateAigcVideoTask":
            entry.update(Category="Image", Usage=spec["usage"][index])
        files.append(entry)
        refs.append({"file": name, "source_sha256": digest(raw), "sent_sha256": digest(data), "sent_bytes": len(data)})
    payload = {"ModelName": spec["model"], "ModelVersion": spec["version"], "FileInfos": files,
               "Prompt": spec["prompt"], "OutputConfig": spec["output"], "SessionId": "kleanpal-repair8-s05-" + job}
    if "seed" in spec:
        payload.update(Seed=spec["seed"], EnhancePrompt="Disabled")
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    if len(body) > 9000000 or sum(ref["sent_bytes"] for ref in refs) > 7000000:
        raise ValueError("payload_size_limit")
    binding = {"job": job, "plan_sha256": digest(plan_bytes), "references": refs,
               "payload_without_account_sha256": digest(body), "payload_without_account_bytes": len(body),
               "runner_sha256": digest(pathlib.Path(__file__).read_bytes()),
               "transport_sha256": digest(pathlib.Path(vod.__file__).read_bytes()),
               "source_use_sha256": digest((ROOT / "source-use-record.json").read_bytes())}
    return spec, payload, binding


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=("endframe", "video"))
    parser.add_argument("mode", choices=("check", "create", "wait"))
    args = parser.parse_args()
    preflight = ROOT / f"{args.job}-preflight.json"
    reservation = ROOT / f"{args.job}-reservation.json"
    created_path = ROOT / f"{args.job}-create.json"
    terminal = ROOT / f"{args.job}-terminal.json"
    if args.mode == "create" and (reservation.exists() or created_path.exists()):
        raise ValueError("already_attempted_query_do_not_resubmit")
    if args.mode == "wait" and terminal.exists():
        print(json.dumps(json.loads(terminal.read_bytes()), indent=2))
        return
    spec, payload, binding = prepare(args.job)
    if args.mode == "check":
        with patch.object(socket, "socket", side_effect=PermissionError("offline_only")):
            try:
                socket.socket()
            except PermissionError:
                binding["socket_denied"] = True
            else:
                raise ValueError("offline_guard_failed")
        vod.write_once(preflight, binding)
        print(json.dumps(binding, indent=2))
        return
    saved = json.loads(preflight.read_bytes())
    if not saved.get("socket_denied") or any(saved.get(k) != v for k, v in binding.items()):
        raise ValueError("preflight_drift")
    if args.mode == "create":
        binding["live_snapshot_digest"] = fact_gate.facts_now()
    auth = vod.credentials()
    opener = urllib.request.build_opener(vod.NoRedirect())
    signal.signal(signal.SIGALRM, vod.deadline)
    if args.mode == "create":
        payload["SubAppId"] = auth[2]
        receipt = dict(binding, attempts=0, state="reserved", credentials_persisted=False,
                       started_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
        vod.write_once(reservation, receipt)
        signal.alarm(60)
        try:
            receipt.update(attempts=1, state="dispatch_attempted", billing_state="unknown")
            status, result = vod.invoke(opener, spec["action"], payload, auth)
            receipt["http_status"] = status
            if "Error" in result:
                receipt.update(state="rejected", error=vod.safe_error(result["Error"], auth))
            elif isinstance(result.get("TaskId"), str):
                receipt.update(state="task_created", task_id=result["TaskId"], request_id=result.get("RequestId"))
            else:
                receipt["state"] = "outcome_unknown_do_not_resubmit"
        except Exception as error:
            receipt.update(state="outcome_unknown_do_not_resubmit", error_type=type(error).__name__)
        finally:
            signal.alarm(0)
            vod.write_once(created_path, receipt)
            print(json.dumps({k: v for k, v in receipt.items() if k not in ("task_id", "request_id")}, indent=2))
        return
    created = json.loads(created_path.read_bytes())
    if created["state"] != "task_created":
        raise ValueError("no_created_task")
    field = "AigcImageTask" if args.job == "endframe" else "AigcVideoTask"
    signal.alarm(510)
    started = time.monotonic()
    last = {"job": args.job, "state": "not_queried"}
    try:
        for i in range(48):
            status, response = vod.invoke(opener, "DescribeTaskDetail", {"SubAppId": auth[2], "TaskId": created["task_id"]}, auth)
            if "Error" in response:
                last = {"job": args.job, "state": "query_rejected", "error": vod.safe_error(response["Error"], auth)}
                break
            task = response.get(field) or {}
            last = {"job": args.job, "state": task.get("Status", "unknown"), "error_code": task.get("ErrCode"),
                    "error_code_ext": task.get("ErrCodeExt"), "query_number": i + 1,
                    "elapsed_seconds": round(time.monotonic() - started, 3), "billing_state": "unknown"}
            with (ROOT / f"{args.job}-queries.jsonl").open("a") as output:
                output.write(json.dumps(last) + "\n")
            if task.get("Status") == "FINISH":
                if task.get("ErrCode") != 0 or task.get("ErrCodeExt") not in (None, "", "SUCCESS"):
                    last.update(state="generation_failed", error=vod.safe_error({"Message": task.get("Message", "")}, auth))
                else:
                    files = task.get("Output", {}).get("FileInfos", [])
                    if len(files) != 1 or not isinstance(files[0].get("FileUrl"), str):
                        last["state"] = "output_ambiguous"
                    else:
                        last["artifact"] = vod.download(files[0]["FileUrl"], ROOT / spec["file"])
                        last["state"] = "downloaded_pending_review"
                vod.write_once(terminal, last)
                break
            if i < 47:
                time.sleep(10)
        print(json.dumps(last, indent=2))
    except Exception as error:
        print(json.dumps({"job": args.job, "state": "query_or_download_interrupted_no_resubmit", "error_type": type(error).__name__}))
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    main()
