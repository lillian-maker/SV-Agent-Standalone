import review_endpoint as review

review.CASES = {
    "readout-samples": {
        "model": "gpt-6-astra",
        "sources": [("nearest-neighbour enlarged unchanged readout crops with extraction times", "readout-time-samples.png", "image")],
        "prompt": "Read the numeric device display in EACH labelled crop, left to right/top to bottom. Times above each crop are extraction labels, not device digits. The twelve crops come from one generated clip; do not assume an intended number. Return JSON with samples [{time_s,observed_display,confidence}], any_clear_reading_other_than_019_or_off:boolean, unclear_transition_frames, limitations. Off or ambiguous segment transitions must not be forced into a readable number. Do not infer physical operation or duration. Keep under 450 words. No private reasoning."
    }
}

if __name__ == "__main__":
    review.runner.FOCUS = review.CASES
    review.runner.main()
