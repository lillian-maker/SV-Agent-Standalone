import review_endpoint as review

review.CASES = {
    "labels-restored": {
        "model": "gpt-6-astra",
        "sources": [("candidate with source-pixel printed-label restoration", "S05-last-labels-restored.png", "image"), ("previous candidate", "S05-last.png", "image"), ("official panel reference", "source-27.2.jpg", "image"), ("starting pose", "S05-first.png", "image")],
        "prompt": "Inspect candidate image1 against the other three. This is a disclosed synthetic endpoint with small printed-label regions restored from perspective-aligned manufacturer pixels; it is NOT a real machine test. Verify whether those label patches align with their physical positions or instead visibly duplicate/overlap letters, whether 0:19 remains readable, controls/branding remain in place, and no new hand/provenance damage occurred. Do not accept just because the description says restored. Return compact JSON: observed_changes, readout_exact, same_control_positions:boolean, label_patches_correctly_aligned:boolean, duplicate_or_corrupt_labels (array), hand_or_provenance_damage:boolean, remaining_differences (array), suitable_as_limited_reconstruction_endpoint:boolean, limitations. Distinguish actual corrupted text from too-small-to-verify text. No legal/physical-device approval. Under 500 words."
    }
}

if __name__ == "__main__":
    review.runner.FOCUS = review.CASES
    review.main = review.runner.main
    review.main()
