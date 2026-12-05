import argparse
import base64
import hashlib
import json
import pathlib
import signal
import socket
import sys
import time
import urllib.request
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "vod-v1"))
import vod_shot as vod


def sha(data):
    return hashlib.sha256(data).hexdigest()


def prepare(job):
    plan = json.loads((ROOT / "correction-plan.json").read_bytes())
    item = plan["jobs"][job]
    if item.get("requires"):
        acceptance = json.loads((ROOT / item["requires"]).read_bytes())
        if acceptance.get("accepted_for_video_input") is not True:
            raise ValueError("corrected_input_not_accepted")
        if acceptance["image_sha256"] != sha((ROOT / item["images"][0]).read_bytes()):
            raise ValueError("accepted_input_changed")
    files, hashes = [], []
    for path in item["images"]:
        resolved = (ROOT / path).resolve()
        if not resolved.is_relative_to(ROOT.parent.resolve()):
            raise ValueError("image_outside_approved_scope")
        data = resolved.read_bytes()
        file = {"Type": "Base64", "Base64": base64.b64encode(data).decode()}
        if item["action"] == "CreateAigcVideoTask":
            file.update(Category="Image", Usage="FirstFrame")
        files.append(file)
        hashes.append({"path": path, "sha256": sha(data), "bytes": len(data)})
    payload = {"ModelName": item["model"], "ModelVersion": item["version"], "FileInfos": files,
               "Prompt": item["prompt"], "OutputConfig": item["output"],
               "SessionId": "kleanpal-20261004-" + job.lower() + "-corrv3"}
    if "seed" in item:
        payload["Seed"] = item["seed"]
    if "negative_prompt" in item:
        payload["NegativePrompt"] = item["negative_prompt"]
        payload["EnhancePrompt"] = "Disabled"
    serialized = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    if len(serialized) > 9000000:
        raise ValueError("body_too_large")
    binding = {"job": job, "action": item["action"], "images": hashes,
               "payload_without_account_sha256": sha(serialized), "payload_without_account_bytes": len(serialized),
               "plan_sha256": sha((ROOT / "correction-plan.json").read_bytes()),
               "runner_sha256": sha(pathlib.Path(__file__).read_bytes()),
               "transport_sha256": sha(pathlib.Path(vod.__file__).read_bytes())}
    return item, payload, binding


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=("S01-image", "S07-video", "S01-video"))
    parser.add_argument("mode", choices=("check", "create", "wait"))
    args = parser.parse_args()
    item, payload, binding = prepare(args.job)
    preflight = ROOT / f"{args.job}-preflight.json"
    reservation = ROOT / f"{args.job}-reservation.json"
    receipt_path = ROOT / f"{args.job}-create.json"
    terminal_path = ROOT / f"{args.job}-terminal.json"
    if args.mode == "check":
        with patch.object(socket, "socket", side_effect=PermissionError("offline_only")):
            try:
                socket.socket()
            except PermissionError:
                binding["socket_denied"] = True
            else:
                raise ValueError("socket_guard_failed")
        vod.write_once(preflight, binding)
        print(json.dumps(binding, indent=2))
        return
    old = json.loads(preflight.read_bytes())
    if any(old.get(k) != v for k, v in binding.items()) or not old.get("socket_denied"):
        raise ValueError("preflight_changed")
    if args.mode == "create" and (reservation.exists() or receipt_path.exists()):
        raise ValueError("already_attempted_no_resubmit")
    if args.mode == "wait" and terminal_path.exists():
        print(json.dumps(json.loads(terminal_path.read_bytes()), indent=2))
        return
    auth = vod.credentials()
    opener = urllib.request.build_opener(vod.NoRedirect())
    signal.signal(signal.SIGALRM, vod.deadline)
    if args.mode == "create":
        payload["SubAppId"] = auth[2]
        receipt = dict(binding, attempts=0, state="reserved", credentials_persisted=False,
                       request_bytes=len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()))
        vod.write_once(reservation, receipt)
        signal.alarm(60)
        started = time.monotonic()
        try:
            receipt.update(attempts=1, state="dispatch_attempted", billing_state="unknown")
            status, result = vod.invoke(opener, item["action"], payload, auth)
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
            receipt["elapsed_seconds"] = round(time.monotonic() - started, 3)
            vod.write_once(receipt_path, receipt)
            print(json.dumps({k:v for k,v in receipt.items() if k not in ("task_id", "request_id")}, indent=2))
        return
    created = json.loads(receipt_path.read_bytes())
    if created.get("state") != "task_created":
        raise ValueError("no_created_task")
    field = "AigcImageTask" if item["action"] == "CreateAigcImageTask" else "AigcVideoTask"
    signal.alarm(510)
    started = time.monotonic()
    last = {"job": args.job, "state": "pending"}
    try:
        for index in range(48):
            status, result = vod.invoke(opener, "DescribeTaskDetail", {"SubAppId": auth[2], "TaskId": created["task_id"]}, auth)
            if "Error" in result:
                last = {"job": args.job, "state": "query_rejected", "error": vod.safe_error(result["Error"], auth)}
                break
            task = result.get(field) or {}
            last = {"job": args.job, "state": task.get("Status", "unknown"), "error_code": task.get("ErrCode"),
                    "error_code_ext": task.get("ErrCodeExt"), "query_number": index + 1,
                    "elapsed_seconds": round(time.monotonic() - started, 3), "billing_state": "unknown"}
            with (ROOT / f"{args.job}-queries.jsonl").open("a") as output:
                output.write(json.dumps(last) + "\n")
            if task.get("Status") == "FINISH":
                if task.get("ErrCode") != 0 or task.get("ErrCodeExt") not in (None, "", "SUCCESS"):
                    last.update(state="failed", error=vod.safe_error({"Message":task.get("Message", "")}, auth))
                else:
                    files = task.get("Output", {}).get("FileInfos", [])
                    if len(files) != 1 or not isinstance(files[0].get("FileUrl"), str):
                        last["state"] = "ambiguous_output"
                    else:
                        last["artifact"] = vod.download(files[0]["FileUrl"], ROOT / item["output_file"])
                        last["state"] = "downloaded_pending_review"
                vod.write_once(terminal_path, last)
                break
            if index < 47:
                time.sleep(10)
        print(json.dumps(last, indent=2))
    except Exception as error:
        print(json.dumps({"job": args.job, "state": "query_interrupted_no_resubmit", "error_type": type(error).__name__}))
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    main()
