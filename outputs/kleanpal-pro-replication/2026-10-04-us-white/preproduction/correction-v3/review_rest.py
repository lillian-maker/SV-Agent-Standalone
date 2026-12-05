import review_correction as review

review.CASES = {
    "S07-rest": {
        "files": [("revised notebook resting-hand clip", "S07-rest-corrected.mp4", "video")],
        "prompt": "Inspect the full five-second video, independently of its label. This is the explicitly revised S07 action: notebook ALREADY OPEN, no page turning; small resting-hand or release motion instead. Check actual hand movement vs a frozen image, stable anatomy, whether fingers merge with notebook/table, whether paper remains flat and connected, and any AI-origin mark. Return JSON with actual_action, natural_hand_motion_visible (boolean), paper_stays_flat (boolean), anatomy_or_contact_defects (array with timestamp/severity), scene_drift (array), provenance_mark_visible (boolean or null), usable_continuous_four_second_range, usable_for_partial_preview (boolean), requires_revision (boolean), limitations. Do not demand a page turn for this revised shot. Do not claim a defect is fixed if motion is just absent; distinguish subtle natural motion from static image. Do not recommend removing AI-origin labels or infer copyright approval."
    }
}

if __name__ == "__main__":
    review.main()
