import argparse
import hashlib
import json
import pathlib
import re

ROOT=pathlib.Path(__file__).resolve().parent


def main():
    p=argparse.ArgumentParser()
    p.add_argument("shot",choices=("S02","S03"))
    a=p.parse_args()
    receipt_path=ROOT/f"{a.shot}-image-review.json"
    receipt=json.loads(receipt_path.read_bytes())
    if receipt["http_status"]!=200 or receipt["finish_reason"]!="stop":
        raise ValueError("incomplete_review")
    findings=json.loads(re.sub(r"^```(?:json)?\s*|\s*```$","",receipt["answer"].strip()))
    if not all(findings.get(k) is True for k in ("geometry_match","physical_plausibility","usable_for_limited_review")):
        raise ValueError("identity_or_structure_not_accepted")
    if findings.get("severe_defects") or findings.get("new_claims_or_source_captions"):
        raise ValueError("severe_defect_or_unapproved_claim")
    if findings.get("requires_revision") is not False:
        raise ValueError("revision_still_required")
    source=ROOT/f"{a.shot}-keyframe.png"
    value={"shot":a.shot,"image_sha256":hashlib.sha256(source.read_bytes()).hexdigest(),"review_sha256":hashlib.sha256(receipt_path.read_bytes()).hexdigest(),"usable_as_local_sample_input":True,"scope":"composition_only_not_verified_completed_action","continuity_limits":findings.get("continuity_limits",[]),"minor_defects":findings.get("minor_defects",[]),"source_permission":"user-directed_local_sample_not_commercial_clearance"}
    with (ROOT/f"{a.shot}-image-acceptance.json").open("x") as out:
        json.dump(value,out,ensure_ascii=False,indent=2)
    print(json.dumps(value,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
