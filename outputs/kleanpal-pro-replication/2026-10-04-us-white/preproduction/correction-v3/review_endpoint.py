import review_correction as review

review.CASES = {
    "S07-endframe": {
        "files": [("original start pose", "../S07-keyframe.jpg", "image"), ("candidate final pose extracted from old clip", "S07-proposed-endframe.png", "image")],
        "prompt": "Inspect these two still images. Determine whether the candidate final pose can be used as a target for a coherent single notebook page turn: page should lie flat after turning, hand resting naturally, no extra fingers, broken paper, duplicated book or major set change. Check original AI-origin marking remains visible. Return JSON with page_lies_flat, natural_hand_pose, same_notebook_scene, original_mark_preserved, each boolean or null; defects (array), suitable_as_endpoint (boolean), limitations. Do not assume a frozen image proves an action completed; this is only endpoint suitability. No recommendation to crop or erase AI markings."
    },
    "S07-endpoint": {
        "files": [("original defective clip", "../vod-v1/S07-generated.mp4", "video"), ("first-frame and last-frame constrained repair", "S07-endpoint-corrected.mp4", "video")],
        "prompt": "Inspect both complete videos without assuming the revision succeeds. Old clip was reported to fuse fingers and paper near 1-2 seconds. Judge whether the new clip really turns ONE connected page from raised to flat and releases it, or merely freezes/crossfades between endpoints. Check finger anatomy, clear hand-paper contact, continuous sheet edges, scene and AI mark stability. Return JSON with actual_action, action_completed (boolean), defects (timestamp,severity,description), hand_page_fusion (boolean), static_or_crossfade_instead_of_motion (boolean), usable_for_partial_preview (boolean), requires_revision (boolean), best_continuous_four_second_range, provenance_marks_preserved (boolean or null), relative_to_old (improved/unchanged/worse/uncertain), limitations. Do not endorse watermark removal, copyright clearance or product claims."
    }
}

if __name__ == "__main__":
    review.main()
