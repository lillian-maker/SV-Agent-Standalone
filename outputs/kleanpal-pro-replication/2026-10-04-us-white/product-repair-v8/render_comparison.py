import hashlib
import json
import pathlib
import subprocess

from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent
WORK = ROOT.parent


def main():
    output = ROOT / "startup-candidate-comparison.mp4"
    if output.exists():
        raise ValueError("existing_comparison_preserved")
    old = WORK / "product-repair-v6/S05-generated.mp4"
    candidate = ROOT / "S05-endpoint-generated.mp4"
    overlay = Image.new("RGBA", (1600, 1200), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = ImageFont.load_default(size=25)
    small = ImageFont.load_default(size=21)
    draw.rectangle((0, 0, 1600, 115), fill="#151b19")
    draw.rectangle((0, 1020, 1600, 1200), fill="#151b19")
    draw.text((30, 20), "S05 CANDIDATE COMPARISON / NEITHER IS A PHYSICAL MACHINE TEST", font=font, fill="#e4c798")
    draw.text((30, 64), "CURRENT EDIT: touch only; no display response", font=small, fill="white")
    draw.text((815, 64), "NOT ADOPTED: generated endpoint-based response", font=small, fill="white")
    draw.text((30, 1045), "Left: actual cycle start remains unproven.", font=small, fill="white")
    draw.text((815, 1045), "Right: transient wrong digits reported near 2s.", font=small, fill="white")
    draw.text((30, 1090), "Original AI/provenance regions are retained through whole-frame fitting.", font=small, fill="#bbc6be")
    draw.text((30, 1130), "The right candidate includes documented source-pixel label repair. Independent digit review was rate-limited.", font=small, fill="#bbc6be")
    picture = ROOT / "comparison-labels.png"
    overlay.save(picture)
    graph = "[0:v]fps=24,scale=500:890:force_original_aspect_ratio=decrease,pad=800:1200:(ow-iw)/2:120:color=0x151b19,setsar=1[left];[1:v]fps=24,scale=500:890:force_original_aspect_ratio=decrease,pad=800:1200:(ow-iw)/2:120:color=0x151b19,setsar=1[right];[left][right]hstack[base];[base][2:v]overlay=0:0:format=auto,format=yuv420p[out]"
    subprocess.run(["ffmpeg", "-v", "error", "-n", "-i", str(old), "-i", str(candidate), "-loop", "1", "-i", str(picture),
                    "-filter_complex", graph, "-map", "[out]", "-an", "-t", "5", "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-movflags", "+faststart", str(output)], check=True, capture_output=True, timeout=90)
    result = {"artifact_type": "rejected_candidate_side_by_side", "left": {"file": str(old.relative_to(WORK)), "sha256": hashlib.sha256(old.read_bytes()).hexdigest()},
              "right": {"file": candidate.name, "sha256": hashlib.sha256(candidate.read_bytes()).hexdigest()},
              "output": output.name, "sha256": hashlib.sha256(output.read_bytes()).hexdigest(), "duration_seconds": 5,
              "audio": "none", "right_candidate_adopted": False, "physical_operation_proven": False,
              "main_edit_changed": False, "all_source_frames_preserved": True}
    with (ROOT / "comparison-receipt.json").open("x") as file:
        json.dump(result, file, indent=2)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
