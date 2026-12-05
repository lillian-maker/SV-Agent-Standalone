import review_correction as review

review.CASES = {
    "S01-isolated": {
        "files": [("only candidate pouring video", "S01-corrected.mp4", "video"), ("separate towel scene reference", "../S06-keyframe.jpg", "image")],
        "prompt": "Inspect ONLY this one pouring video and separate towel-scene image. Do not assume which is older or that any requested correction happened. At 0, 1, 2, 3, 4 seconds, describe the visible horizontal countertop material OUTSIDE the stainless metal sink flange/lip (distinguish metal rim from worktop), bottle mouth, liquid stream, and whether surface textures change between frames. Then compare countertop material category and tone to the towel scene reference. Report if the stream exits the bottle opening and reaches the sink, if there is hand/paper-like morphing, if the bottle has emptied by the end or merely stops pouring. Return JSON: timed_observations, countertop_category, countertop_category_matches_reference, countertop_texture_changes, open_mouth_pouring_visible, empties_completely_by_end, visible_defects, usable_continuous_range_seconds, source_ai_marks_preserved, suitable_for_partial_preview, limitations. Brief Chinese descriptions are preferred. Do not turn a metal sink rim into a claim of a grey countertop. Do not promise photorealism or human acceptance. No watermark removal advice."
    }
}

if __name__ == "__main__":
    review.main()
