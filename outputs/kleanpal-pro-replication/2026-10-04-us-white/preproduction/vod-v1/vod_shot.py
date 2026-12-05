import argparse
import base64
import datetime
import hashlib
import hmac
import ipaddress
import json
import pathlib
import re
import signal
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent
HOST = "vod.tencentcloudapi.com"
TRANSCRIPT = pathlib.Path("/Users/lute/.qoder-cn/projects/-Users-lute-project-ai-video/0042a05b-6e6f-4fc5-83ab-bae4627f55a4.jsonl")
CONTENT_TYPE = "application/json; charset=utf-8"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write_once(path, value):
    with path.open("x") as output:
        json.dump(value, output, ensure_ascii=False, indent=2)


def credentials():
    matches = []
    with TRANSCRIPT.open() as source:
        for line in source:
            record = json.loads(line)
            if record.get("type") != "user":
                continue
            message = record.get("message", {})
            content = message.get("content", [])
            text = content if isinstance(content, str) else "\n".join(item.get("text", "") for item in content if isinstance(item, dict))
            if "对于视频生成，同样可以使用腾讯云提供的 VOD" not in text:
                continue
            parsed = {field: re.search(pattern, text) for field, pattern in {
                "id": r"SecretId\s*[:：]\s*(\S+)",
                "key": r"SecretKey\s*[:：]\s*(\S+)",
                "app": r"subappid\s*[:：]\s*(\d+)",
            }.items()}
            if all(parsed.values()):
                matches.append((parsed["id"].group(1), parsed["key"].group(1), int(parsed["app"].group(1))))
    if len(matches) != 1:
        raise ValueError("authorized_credential_source_not_unique")
    return matches[0]


def sign(secret_id, secret_key, action, body, timestamp):
    date = datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc).strftime("%Y-%m-%d")
    scope = date + "/vod/tc3_request"
    signed_headers = "content-type;host;x-tc-action"
    canonical_headers = f"content-type:{CONTENT_TYPE}\nhost:{HOST}\nx-tc-action:{action.lower()}\n"
    canonical = "POST\n/\n\n" + canonical_headers + "\n" + signed_headers + "\n" + sha(body)
    to_sign = "TC3-HMAC-SHA256\n" + str(timestamp) + "\n" + scope + "\n" + sha(canonical.encode())
    date_key = hmac.new(("TC3" + secret_key).encode(), date.encode(), hashlib.sha256).digest()
    service_key = hmac.new(date_key, b"vod", hashlib.sha256).digest()
    signing_key = hmac.new(service_key, b"tc3_request", hashlib.sha256).digest()
    signature = hmac.new(signing_key, to_sign.encode(), hashlib.sha256).hexdigest()
    return {
        "Authorization": f"TC3-HMAC-SHA256 Credential={secret_id}/{scope}, SignedHeaders={signed_headers}, Signature={signature}",
        "Content-Type": CONTENT_TYPE, "Host": HOST, "X-TC-Action": action,
        "X-TC-Version": "2018-07-17", "X-TC-Timestamp": str(timestamp),
    }


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("redirect_blocked")


def invoke(opener, action, payload, auth):
    secret_id, secret_key, _ = auth
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    request = urllib.request.Request("https://" + HOST + "/", data=body, method="POST", headers=sign(secret_id, secret_key, action, body, int(time.time())))
    try:
        response = opener.open(request, timeout=45)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        status = response.code
        raw = response.read(2097153)
    if len(raw) > 2097152:
        raise ValueError("response_size_limit")
    result = json.loads(raw)
    if not isinstance(result, dict) or not isinstance(result.get("Response"), dict):
        raise ValueError("unexpected_response_shape")
    return status, result["Response"]


def safe_error(error, auth):
    out = {}
    for field in ("Code", "Message"):
        text = str(error.get(field, ""))
        for secret in auth[:2]:
            text = text.replace(secret, "[REDACTED]")
        text = re.sub(r"https?://[^\s\"<>]+", "[URL]", text)
        text = re.sub(r"[A-Za-z0-9+/=_-]{80,}", "[LONG_VALUE]", text)
        out[field] = text[:1200]
    return out


def build(shot):
    plan_bytes = (ROOT / "shot-plan.json").read_bytes()
    plan = json.loads(plan_bytes)
    item = plan["shots"][shot]
    image = (ROOT.parent / item["image"]).read_bytes()
    if len(image) > 7000000:
        raise ValueError("input_size_limit")
    payload = {
        "ModelName": plan["model"]["name"], "ModelVersion": plan["model"]["version"],
        "FileInfos": [{"Type": "Base64", "Category": "Image", "Base64": base64.b64encode(image).decode(), "Usage": "FirstFrame"}],
        "Prompt": item["prompt"], "NegativePrompt": item["negative_prompt"], "EnhancePrompt": "Disabled",
        "Seed": item["seed"], "SessionId": "kleanpal-20261004-" + shot.lower() + "-kling26-v1",
        "OutputConfig": {"StorageMode": "Temporary", "Duration": 5, "Resolution": "720P",
                         "AudioGeneration": "Disabled", "InputComplianceCheck": "Enabled", "OutputComplianceCheck": "Enabled"},
    }
    binding = {"shot": shot, "plan_sha256": sha(plan_bytes), "image_sha256": sha(image), "image_bytes": len(image),
               "payload_without_account_sha256": sha(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()),
               "runner_sha256": sha(pathlib.Path(__file__).read_bytes()), "model": plan["model"],
               "duration_seconds": 5, "resolution": "720P", "input_origin": "current_workflow_original_generated_image"}
    return payload, binding


def deadline(*_):
    raise TimeoutError("operation_deadline")


def download(url, destination):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ValueError("download_url_rejected")
    addresses = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError("download_address_rejected")
    opener = urllib.request.build_opener(NoRedirect())
    with opener.open(url, timeout=45) as response:
        raw = response.read(80000001)
    if len(raw) > 80000000:
        raise ValueError("download_size_limit")
    with destination.open("xb") as output:
        output.write(raw)
    return {"file": destination.name, "bytes": len(raw), "sha256": sha(raw)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("shot", choices=("S01", "S06", "S07"))
    parser.add_argument("mode", choices=("check", "create", "wait"))
    args = parser.parse_args()
    payload, binding = build(args.shot)
    preflight = ROOT / f"{args.shot}-preflight.json"
    reservation = ROOT / f"{args.shot}-reservation.json"
    created_path = ROOT / f"{args.shot}-create-receipt.json"
    if args.mode == "check":
        with patch.object(socket, "socket", side_effect=PermissionError("offline_only")):
            try:
                socket.socket()
            except PermissionError:
                binding["socket_creation_denied"] = True
            expected = "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"
            if hmac.new(bytes.fromhex("0b" * 20), b"Hi There", hashlib.sha256).hexdigest() != expected:
                raise ValueError("HMAC_self_test_failed")
            headers = sign("test-id", "test-key", "CreateAigcVideoTask", b"{}", 0)
            if "/1970-01-01/vod/tc3_request" not in headers["Authorization"] or headers["X-TC-Timestamp"] != "0":
                raise ValueError("signature_scope_failed")
        binding.update(hmac_self_test=True, signature_scope_test=True, credential_values_loaded=False, network_calls=0)
        write_once(preflight, binding)
        print(json.dumps(binding, indent=2))
        return
    old = json.loads(preflight.read_bytes())
    if any(old.get(k) != v for k, v in binding.items()) or not old.get("socket_creation_denied"):
        raise ValueError("preflight_drift")
    if args.mode == "create" and (reservation.exists() or created_path.exists()):
        raise ValueError("creation_already_attempted_query_do_not_retry")
    auth = credentials()
    opener = urllib.request.build_opener(NoRedirect())
    if args.mode == "create":
        payload["SubAppId"] = auth[2]
        receipt = dict(binding, started_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                       attempts=0, credentials_persisted=False, body_bytes=len(json.dumps(payload,separators=(",", ":")).encode()),
                       billing_state="not_dispatched", state="reserved")
        write_once(reservation, receipt)
        signal.signal(signal.SIGALRM, deadline)
        signal.alarm(60)
        try:
            receipt.update(attempts=1, billing_state="unknown", state="dispatch_attempted")
            status, result = invoke(opener, "CreateAigcVideoTask", payload, auth)
            receipt["http_status"] = status
            if "Error" in result:
                receipt.update(state="rejected", error=safe_error(result["Error"], auth))
            elif isinstance(result.get("TaskId"), str):
                receipt.update(state="task_created", task_id=result["TaskId"], request_id=result.get("RequestId"))
            else:
                receipt["state"] = "response_ambiguous_do_not_resubmit"
        except Exception as error:
            receipt.update(state="outcome_unknown_do_not_resubmit", error_type=type(error).__name__)
        finally:
            signal.alarm(0)
            write_once(created_path, receipt)
            print(json.dumps({k:v for k,v in receipt.items() if k not in ("task_id", "request_id")}, indent=2))
        return
    created = json.loads(created_path.read_bytes())
    if created.get("state") != "task_created":
        raise ValueError("no_created_task_to_query")
    result_file = ROOT / f"{args.shot}-terminal.json"
    if result_file.exists():
        print(json.dumps(json.loads(result_file.read_bytes()), indent=2))
        return
    started = time.monotonic()
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(510)
    last = {"shot": args.shot, "state": "not_queried", "generation_submit_count": 1}
    try:
        for attempt in range(1, 49):
            status, result = invoke(opener, "DescribeTaskDetail", {"SubAppId": auth[2], "TaskId": created["task_id"]}, auth)
            if "Error" in result:
                last = {"shot": args.shot, "state": "query_rejected", "error": safe_error(result["Error"], auth)}
                break
            task = result.get("AigcVideoTask") or {}
            state = task.get("Status")
            last = {"shot": args.shot, "state": state or result.get("Status", "unknown"), "progress": task.get("Progress"),
                    "error_code": task.get("ErrCode"), "error_code_ext": task.get("ErrCodeExt"), "query_number": attempt,
                    "elapsed_seconds": round(time.monotonic()-started, 3), "billing_state": "unknown"}
            with (ROOT / f"{args.shot}-query-events.jsonl").open("a") as output:
                output.write(json.dumps(last) + "\n")
            if state == "FINISH":
                if task.get("ErrCode") != 0 or task.get("ErrCodeExt") not in (None, "", "SUCCESS"):
                    last["state"] = "generation_failed"
                    last["message"] = safe_error({"Message":task.get("Message", "")}, auth)["Message"]
                else:
                    files = task.get("Output", {}).get("FileInfos", [])
                    urls = [f.get("FileUrl") for f in files if isinstance(f.get("FileUrl"),str)]
                    if len(urls) != 1:
                        last["state"] = "output_ambiguous"
                    else:
                        last["artifact"] = download(urls[0], ROOT / f"{args.shot}-generated.mp4")
                        last["state"] = "downloaded_pending_media_review"
                write_once(result_file, last)
                break
            if attempt < 48:
                time.sleep(10)
        print(json.dumps(last, indent=2))
    except Exception as error:
        print(json.dumps({"shot":args.shot,"state":"query_or_download_interrupted_do_not_resubmit","error_type":type(error).__name__}))
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    main()
