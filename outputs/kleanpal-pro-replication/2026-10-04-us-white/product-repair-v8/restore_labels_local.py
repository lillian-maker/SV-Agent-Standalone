import hashlib
import json
import pathlib

import cv2
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    receipt = json.loads((ROOT / "label-restoration-receipt.json").read_bytes())
    alignment = json.loads((ROOT / "local-label-alignment.json").read_bytes())
    source = cv2.imread(str(ROOT / receipt["source_file"]))
    original = cv2.imread(str(ROOT / receipt["candidate_before_file"]))
    assert source is not None and original is not None
    assert sha((ROOT / receipt["source_file"]).read_bytes()) == receipt["source_sha256"]
    assert sha((ROOT / receipt["candidate_before_file"]).read_bytes()) == receipt["candidate_before_sha256"]
    height, width = original.shape[:2]
    H = np.asarray(receipt["homography"], dtype=np.float64)
    corrected = original.copy()
    changed_support = np.zeros((height, width), dtype=bool)
    regions = []
    for item in alignment:
        if item["correlation"] < 0.5:
            raise ValueError("label_match_insufficient")
        x1, y1, x2, y2 = item["local_match_box"]
        dx, dy = item["shift"]
        translated = np.array([[1, 0, dx], [0, 1, dy], [0, 0, 1]], dtype=np.float64) @ H
        warp = cv2.warpPerspective(source, translated, (width, height), flags=cv2.INTER_CUBIC)
        patch = warp[y1:y2, x1:x2].astype(np.float32)
        target = original[y1:y2, x1:x2].astype(np.float32)
        border = np.zeros(target.shape[:2], dtype=bool)
        border[:2] = True
        border[-2:] = True
        border[:, :2] = True
        border[:, -2:] = True
        source_black = np.percentile(patch[border], 25, axis=0)
        target_black = np.percentile(target[border], 25, axis=0)
        patch = np.clip(patch + target_black - source_black, 0, 255)
        blend = np.ones(target.shape[:2], dtype=np.float32)
        blend[0] = 0.35
        blend[-1] = 0.35
        blend[:, 0] = 0.35
        blend[:, -1] = 0.35
        result = target * (1 - blend[:, :, None]) + patch * blend[:, :, None]
        corrected[y1:y2, x1:x2] = np.round(result).astype(np.uint8)
        changed_support[y1:y2, x1:x2] = True
        regions.append({"label": item["label"], "rectangle": item["local_match_box"],
                        "translation": item["shift"], "correlation": item["correlation"],
                        "background_adjustment_bgr": (target_black - source_black).round(3).tolist()})
    assert int(changed_support.sum()) < 4000
    assert np.array_equal(original[~changed_support], corrected[~changed_support])
    assert np.array_equal(original[1000:], corrected[1000:])
    output = ROOT / "S05-last-local-labels.png"
    if output.exists():
        raise ValueError("existing_output_preserved")
    assert cv2.imwrite(str(output), corrected)
    record = {"operation": "per_label_source_pixel_translation_and_background_matching",
              "source": receipt["source_file"], "source_sha256": receipt["source_sha256"],
              "base": receipt["candidate_before_file"], "base_sha256": receipt["candidate_before_sha256"],
              "output": output.name, "output_sha256": sha(output.read_bytes()),
              "replaces_rejected_patch_not_original": True, "regions": regions,
              "changed_support_pixels": int(changed_support.sum()),
              "all_other_pixels_unchanged": True, "lower_provenance_region_unchanged": True,
              "display_numbers_edited": False, "photographic_or_operational_proof": False,
              "review_state": "pending"}
    with (ROOT / "local-label-restoration-receipt.json").open("x") as handle:
        json.dump(record, handle, indent=2)
    print(json.dumps({k: v for k, v in record.items() if k != "regions"}, indent=2))


if __name__ == "__main__":
    main()
