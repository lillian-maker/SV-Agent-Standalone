import argparse
import hashlib
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("shot", choices=("S02", "S03", "S04", "S05", "S08"))
    args = parser.parse_args()
    receipt_path = ROOT / f"{args.shot}-image-review.json"
    receipt = json.loads(receipt_path.read_bytes())
    if receipt.get("http_status") != 200 or receipt.get("finish_reason") != "stop":
        raise ValueError("review_incomplete")
    result = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", receipt["answer"].strip()))
    required = ("identity_consistent", "suitable_for_local_draft")
    if not all(result.get(k) is True for k in required) or result.get("requires_revision") is not False:
        raise ValueError("keyframe_review_not_passed")
    if result.get("correct_compartment_and_assembly") is not True:
        raise ValueError("compartment_or_assembly_unverified")
    if result.get("unsupported_claim_text") or result.get("copied_source_people_or_captions"):
        raise ValueError("visible_surface_not_accepted")
    image = ROOT / f"{args.shot}-keyframe.png"
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    terminal = json.loads((ROOT / f"{args.shot}-image-terminal.json").read_bytes())
    if digest != terminal["artifact"]["sha256"]:
        raise ValueError("image_changed")
    record = {"shot":args.shot, "usable_as_local_sample_input": True, "image_sha256": digest,
              "review_sha256": hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
              "basis":"reviewed_provider_observation_for_local_sample_not_physical_certification",
              "remaining_reference_conflicts": result.get("reference_conflicts", []),
              "limits": result.get("confidence_limits"), "commercial_or_publication_approval":False}
    with (ROOT / f"{args.shot}-image-acceptance.json").open("x") as output:
        json.dump(record, output, ensure_ascii=False, indent=2)
    print(json.dumps(record, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
