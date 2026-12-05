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


def main():
    if sys.argv[1:] not in (["check"], ["create"], ["wait"]):
        raise ValueError("invalid_mode")
    mode = sys.argv[1]
    body = (ROOT / "S07-endpoint-request.json").read_bytes()
    payload = json.loads(body)
    binding = {"request_sha256": vod.sha(body), "request_bytes_without_account": len(body),
               "runner_sha256": vod.sha(pathlib.Path(__file__).read_bytes()), "job": "S07-endpoint"}
    preflight = ROOT / "S07-endpoint-preflight.json"
    creation = ROOT / "S07-endpoint-create.json"
    reservation = ROOT / "S07-endpoint-reservation.json"
    terminal = ROOT / "S07-endpoint-terminal.json"
    if mode == "check":
        assert payload["ModelName"] == "Kling" and payload["ModelVersion"] == "2.6"
        assert [item["Usage"] for item in payload["FileInfos"]] == ["FirstFrame", "LastFrame"]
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
    prior = json.loads(preflight.read_bytes())
    if any(prior.get(k) != v for k, v in binding.items()) or not prior["socket_denied"]:
        raise ValueError("binding_changed")
    if mode == "create" and (creation.exists() or reservation.exists()):
        raise ValueError("already_submitted_no_retry")
    auth = vod.credentials()
    opener = urllib.request.build_opener(vod.NoRedirect())
    signal.signal(signal.SIGALRM, vod.deadline)
    if mode == "create":
        payload["SubAppId"] = auth[2]
        receipt = dict(binding, attempts=0, credentials_persisted=False, state="reserved")
        vod.write_once(reservation, receipt)
        signal.alarm(60)
        try:
            receipt.update(attempts=1, state="dispatch_attempted", billing_state="unknown")
            status, result = vod.invoke(opener, "CreateAigcVideoTask", payload, auth)
            receipt["http_status"] = status
            if "Error" in result:
                receipt.update(state="rejected", error=vod.safe_error(result["Error"], auth))
            elif isinstance(result.get("TaskId"), str):
                receipt.update(state="task_created", task_id=result["TaskId"])
            else:
                receipt["state"] = "unknown_do_not_retry"
        except Exception as error:
            receipt.update(state="unknown_do_not_retry", error_type=type(error).__name__)
        finally:
            signal.alarm(0)
            vod.write_once(creation, receipt)
            print(json.dumps({k:v for k,v in receipt.items() if k != "task_id"}, indent=2))
        return
    created = json.loads(creation.read_bytes())
    if created["state"] != "task_created":
        raise ValueError("no_created_task")
    if terminal.exists():
        print(json.dumps(json.loads(terminal.read_bytes()), indent=2))
        return
    signal.alarm(510)
    started = time.monotonic()
    last = {"state": "pending"}
    try:
        for index in range(48):
            status, result = vod.invoke(opener, "DescribeTaskDetail", {"SubAppId": auth[2], "TaskId": created["task_id"]}, auth)
            if "Error" in result:
                last = {"state": "query_rejected", "error": vod.safe_error(result["Error"], auth)}
                break
            task = result.get("AigcVideoTask") or {}
            last = {"state": task.get("Status", "unknown"), "error_code": task.get("ErrCode"),
                    "error_code_ext": task.get("ErrCodeExt"), "query_count": index + 1,
                    "elapsed_seconds": round(time.monotonic() - started, 3), "billing_state": "unknown"}
            with (ROOT / "S07-endpoint-query.jsonl").open("a") as output:
                output.write(json.dumps(last) + "\n")
            if task.get("Status") == "FINISH":
                if task.get("ErrCode") != 0 or task.get("ErrCodeExt") not in (None, "", "SUCCESS"):
                    last.update(state="failed", error=vod.safe_error({"Message":task.get("Message", "")}, auth))
                else:
                    files = task.get("Output", {}).get("FileInfos", [])
                    if len(files) != 1 or not isinstance(files[0].get("FileUrl"), str):
                        last["state"] = "output_ambiguous"
                    else:
                        last["artifact"] = vod.download(files[0]["FileUrl"], ROOT / "S07-endpoint-corrected.mp4")
                        last["state"] = "downloaded_pending_review"
                vod.write_once(terminal, last)
                break
            if index < 47:
                time.sleep(10)
        print(json.dumps(last, indent=2))
    except Exception as error:
        print(json.dumps({"state": "query_or_download_interrupted_no_resubmit", "error_type": type(error).__name__}))
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    main()
