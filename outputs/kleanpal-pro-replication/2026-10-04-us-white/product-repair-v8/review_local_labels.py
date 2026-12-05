import review_endpoint as review

review.CASES = {
    "local-labels": {
        "model": "gpt-6-astra",
        "sources": [("locally aligned label correction", "S05-last-local-labels.png", "image"), ("original generated endpoint before local corrections", "S05-last.png", "image"), ("manufacturer label pixels reference", "source-27.2.jpg", "image")],
        "prompt": "Inspect candidate image1 at its native resolution against image2/3. It is a disclosed synthetic endpoint, not an actual machine test. Assess whether printed-label patches are aligned without visible duplicate words, glaring patch boxes or corrupted glyphs, whether the same physical control positions/logo remain, and whether numeric readout is exactly 0:19. Tiny glyph uncertainty must be reported, but distinguish it from a visible duplicated/shifted label. Do not infer success from 'correction'. Return compact JSON: readout_exact, control_geometry_unchanged:boolean, duplicate_or_corrupt_labels (array), conspicuous_patch_edges (array), extra_hand_or_objects:boolean, remaining_uncertainties (array), suitable_for_local_reconstruction_endpoint:boolean, limitations. Keep under 450 words. No physical-device or commercial certification."
    }
}

if __name__ == "__main__":
    review.runner.FOCUS = review.CASES
    review.runner.main()
