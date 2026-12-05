import argparse
import base64
import hashlib
import json
import pathlib
import re
import signal
import socket
import sys
import time
import urllib.error
import urllib.request
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, "/tmp/mmu-native-media-qksna7kd")
import send

PROMPT = """Inspect the entire attached 30-second local review edit. It is NOT approved advertising or an operating tutorial. Independently observe what actually appears rather than accepting warning text as proof. Return concise Chinese JSON with:
- timeline: each S01 to S08, approximate start/end, actual observed action, whether held still or genuinely moving.
- product_identity_continuity: changes in white/mint shell, lid/handle, front controls, separate tank, hose, rack/bottle counts, warning marks; distinguish viewpoint uncertainty from clear alterations.
- critical_action_findings: wrong fill cavity, tablet on rotating hub or imaginary dispenser, bottles upright or hand/glass penetration, wrong start button, open lid during spray, instant cleaning/cooling implications. Say uncertain rather than inventing.
- text_and_audio: transcribe legible overlays, product/digital labels, promotional/performance wording; note voiceover, instrumental music, AI-origin marks.
- sequence_integrity: this is a compressed edited routine, not proof operations happened concurrently or completed in 30 seconds. Distinguish a closed-lid starting shot from an actual closing action; do not claim an empty bottle when liquid remains.
- layout_and_disclosure: can the local-review/AI labels and per-shot caveats be read? Any cropping, overlap or removed original AI marks?
- substantive_defects: list severity/timing/evidence for each, even if another field says usable.
- screening_only_usable: boolean; final_product_demo_ready: boolean; limitations.
In this revision S02 intentionally shows the detached reservoir filling at the sink, not filling a mounted machine. S05 intentionally shows a tap with the display dark: judge contact separately from machine activation. S03 remains an unverified static preparation pose. Do not invent a real tablet landing or declare startup from touching a button. Never treat no placeholders as completion. Do not recommend removing watermarks, invent labels, approve rights or infer physical efficacy. No hidden reasoning. Under 4500 output tokens."""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=("check","send"))
    args=parser.parse_args()
    video=ROOT/"kleanpal-variant-review.mp4"
    data=video.read_bytes()
    assembly=json.loads((ROOT/"assembly-receipt.json").read_bytes())
    entry=next(x for x in assembly["outputs"] if x["role"]=="variant")
    if sha(data)!=entry["sha256"]:
        raise ValueError("assembled_media_changed")
    body=json.dumps({"model":"gemini-3.8-flash","messages":[{"role":"user","content":[{"type":"text","text":PROMPT},{"type":"video_url","video_url":{"url":"data:video/mp4;base64,"+base64.b64encode(data).decode()}}]}],"stream":False,"max_tokens":4500},separators=(",",":")).encode()
    if len(body)>50000000:
        raise ValueError("request_size_limit")
    binding={"asset_sha256":sha(data),"asset_bytes":len(data),"request_sha256":sha(body),"request_bytes":len(body),"runner_sha256":sha(pathlib.Path(__file__).read_bytes())}
    pre=ROOT/"final-qa-preflight.json"
    reserve=ROOT/"final-qa-reservation.json"
    dest=ROOT/"final-qa-receipt.json"
    if reserve.exists() or dest.exists():
        raise ValueError("already_attempted")
    if args.mode=="check":
        with patch.object(socket,"socket",side_effect=PermissionError("offline_only")):
            try:socket.socket()
            except PermissionError:binding["socket_denied"]=True
            else:raise ValueError("offline_guard_failed")
        send.save_new(pre,binding)
        print(json.dumps(binding,indent=2))
        return
    previous=json.loads(pre.read_bytes())
    if not previous.get("socket_denied") or any(previous.get(k)!=v for k,v in binding.items()):
        raise ValueError("preflight_drift")
    key,proxy,before=send.credential()
    receipt=dict(binding,attempts=0,credentials_persisted=False)
    send.save_new(reserve,receipt)
    signal.signal(signal.SIGALRM,send.deadline)
    signal.alarm(210)
    start=time.monotonic()
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({"https":proxy}),send.NoRedirect())
        request=urllib.request.Request(send.ENDPOINT,data=body,method="POST",headers={"Authorization":"Bearer "+key,"Content-Type":"application/json","Accept":"application/json"})
        receipt.update(attempts=1,state="dispatch_attempted",billing_state="unknown")
        try:response=opener.open(request,timeout=180)
        except urllib.error.HTTPError as error:response=error
        with response:
            receipt["http_status"]=response.code
            raw=response.read(131073)
        if len(raw)>131072:raise ValueError("response_size_limit")
        result=json.loads(raw)
        if receipt["http_status"]!=200:
            receipt.update(state="http_rejected",error=send.sanitize(json.dumps(result.get("error",{})),key))
        else:
            choice=result["choices"][0]
            receipt["finish_reason"]=choice.get("finish_reason")
            receipt["usage"]={k:v for k,v in result.get("usage",{}).items() if k in ("prompt_tokens","completion_tokens","total_tokens") and type(v)is int}
            text=choice.get("message",{}).get("content")
            if isinstance(text,str) and text.strip():
                receipt["answer"]=re.sub(r"https?://[^\s\"<>]+","[URL]",text.replace(key,"[REDACTED]"))[:48000]
                receipt["state"]="received_unreviewed"
            else:receipt["state"]="empty_content"
    except Exception as error:
        receipt.update(state="failed",error_type=type(error).__name__)
    finally:
        signal.alarm(0)
        receipt["elapsed_seconds"]=round(time.monotonic()-start,3)
        receipt["settings_unchanged"]=sha(send.SETTINGS.read_bytes())==before
        send.save_new(dest,receipt)
        print(json.dumps(receipt,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
