import hashlib
import json
import pathlib

import cv2
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent
REGIONS = {
    "no_water": [843, 366, 935, 391],
    "drying": [862, 419, 936, 442],
    "steam_status": [1218, 379, 1285, 401],
    "fresh_air": [1218, 432, 1314, 458],
    "storage_label": [1218, 598, 1344, 637],
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    source_path = ROOT / "source-27.2.jpg"
    target_path = ROOT / "S05-last.png"
    source = cv2.imread(str(source_path))
    target = cv2.imread(str(target_path))
    assert source is not None and target is not None
    detector = cv2.SIFT_create(nfeatures=4500)
    k1, d1 = detector.detectAndCompute(cv2.cvtColor(source, cv2.COLOR_BGR2GRAY), None)
    k2, d2 = detector.detectAndCompute(cv2.cvtColor(target, cv2.COLOR_BGR2GRAY), None)
    matches = [a for a, b in cv2.BFMatcher().knnMatch(d1, d2, k=2) if a.distance < 0.72 * b.distance]
    a = np.float32([k1[m.queryIdx].pt for m in matches])
    b = np.float32([k2[m.trainIdx].pt for m in matches])
    H, inliers = cv2.findHomography(a, b, cv2.RANSAC, 4.0)
    if H is None or inliers is None or int(inliers.sum()) < 20:
        raise ValueError("alignment_insufficient")
    selected = inliers.ravel().astype(bool)
    projected = cv2.perspectiveTransform(a.reshape(-1, 1, 2), H).reshape(-1, 2)
    errors = np.linalg.norm(projected[selected] - b[selected], axis=1)
    if float(np.median(errors)) > 2.0:
        raise ValueError("alignment_error")
    mask = np.zeros(source.shape[:2], dtype=np.uint8)
    region_projection = {}
    for name, (x1, y1, x2, y2) in REGIONS.items():
        mask[y1:y2, x1:x2] = 255
        pts = np.float32([[[x1, y1], [x2, y1], [x2, y2], [x1, y2]]])
        region_projection[name] = cv2.perspectiveTransform(pts, H)[0].round(3).tolist()
    height, width = target.shape[:2]
    warped = cv2.warpPerspective(source, H, (width, height), flags=cv2.INTER_CUBIC)
    warped_mask = cv2.warpPerspective(mask, H, (width, height), flags=cv2.INTER_LINEAR)
    alpha = cv2.GaussianBlur(warped_mask, (3, 3), 0.6).astype(np.float32) / 255
    if not 0 < np.count_nonzero(alpha) < height * width * 0.015:
        raise ValueError("patch_scope_exceeded")
    output = np.clip(target * (1 - alpha[:, :, None]) + warped * alpha[:, :, None], 0, 255).round().astype(np.uint8)
    untouched = alpha == 0
    assert np.array_equal(output[untouched], target[untouched])
    assert np.array_equal(output[1000:], target[1000:])
    repaired = ROOT / "S05-last-labels-restored.png"
    if repaired.exists():
        raise ValueError("existing_repair_preserved")
    assert cv2.imwrite(str(repaired), output)
    # The patch is labelled compositing, not evidence of a physical device response.
    receipt = {
        "operation": "source_pixel_label_reprojection_for_synthetic_endpoint",
        "source_file": source_path.name, "source_sha256": sha(source_path.read_bytes()),
        "candidate_before_file": target_path.name, "candidate_before_sha256": sha(target_path.read_bytes()),
        "candidate_after_file": repaired.name, "candidate_after_sha256": sha(repaired.read_bytes()),
        "source_regions_xyxy": REGIONS, "projected_region_corners": region_projection,
        "homography": H.tolist(), "alignment_inliers": int(inliers.sum()),
        "alignment_median_error_pixels": float(np.median(errors)),
        "modified_support_pixels": int(np.count_nonzero(alpha)),
        "outside_patch_pixel_identical": True, "lower_provenance_region_unchanged": True,
        "digit_display_pixels_repainted": False,
        "scope": "local_reconstruction_not_a_real_operating_test",
        "acceptance": "pending_review", "commercial_licence": "not_verified",
    }
    with (ROOT / "label-restoration-receipt.json").open("x") as file:
        json.dump(receipt, file, indent=2)
    print(json.dumps({k:v for k,v in receipt.items() if k not in ("homography", "projected_region_corners")}, indent=2))


if __name__ == "__main__":
    main()
