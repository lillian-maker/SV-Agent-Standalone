import hashlib
import json
import pathlib
import subprocess
import textwrap

from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent
BOARD_ROOT = ROOT.parents[1]
STORYBOARD = BOARD_ROOT / "storyboard-silent-v1.json"
PREPRODUCTION = ROOT.parent
WIDTH, HEIGHT = 576, 1024
FONT = ImageFont.load_default(size=24)
SMALL = ImageFont.load_default(size=18)
TITLE = ImageFont.load_default(size=32)

DETAILS = {
    "S01": ("Empty the bottle", "S01-keyframe-v2.jpg", "Opening keyframe only; pouring motion is not generated."),
    "S02": ("Prepare water and drainage", None, "Needs exact US White product, water-tank and hose references."),
    "S03": ("Add the specified tablet", None, "Needs approved open-cavity and detergent-placement reference."),
    "S04": ("Load bottles and accessories", None, "Needs verified rack, nozzle and compatible bottle placement."),
    "S05": ("Close the lid and start", None, "Needs correct lid, dry-hand controls and program reference."),
    "S06": ("Return the hand towel", "S06-keyframe.jpg", "Still keyframe only; countertop continuity needs revision."),
    "S07": ("Continue the evening routine", "S07-keyframe.jpg", "Still keyframe only; no speech or product-outcome claim."),
    "S08": ("Product identity close", None, "Needs exact product reference. No finished-cycle result implied."),
}


def lines(draw, text, xy, font, width, color, spacing):
    x, y = xy
    for line in textwrap.wrap(text, width=width):
        draw.text((x, y), line, font=font, fill=color)
        y += spacing
    return y


def run(args):
    return subprocess.run(args, check=True, capture_output=True, timeout=90)


def main():
    board = json.loads(STORYBOARD.read_bytes())
    assert board["configuration"]["duration_seconds"] == 30
    output_video = ROOT / "silent-timing-preview.mp4"
    if output_video.exists():
        raise ValueError("existing_preview_preserved")
    frames = []
    records = []
    for shot in board["shots"]:
        sid = shot["id"]
        title, asset, note = DETAILS[sid]
        image = Image.new("RGB", (WIDTH, HEIGHT), "#151b19")
        draw = ImageDraw.Draw(image)
        draw.text((28, 23), "TIMING PREVIEW / NOT A FINISHED VIDEO", font=SMALL, fill="#e4c798")
        draw.text((28, 54), f"{sid}   {shot['start_s']:02d}-{shot['end_s']:02d}s", font=FONT, fill="#f5f2e9")
        if asset:
            with Image.open(PREPRODUCTION / asset) as source:
                source = source.convert("RGB")
                source.thumbnail((WIDTH - 36, 744))
                image.paste(source, ((WIDTH - source.width) // 2, 100 + (744 - source.height) // 2))
            draw.text((28, 854), "GENERATED STILL / MOTION NOT RENDERED", font=SMALL, fill="#e4c798")
        else:
            draw.rounded_rectangle((28, 132, WIDTH - 28, 810), radius=14, outline="#536a5b", width=2)
            draw.text((56, 205), "PRODUCT SHOT PENDING", font=FONT, fill="#e4c798")
            lines(draw, title, (56, 265), TITLE, 24, "#f5f2e9", 43)
            lines(draw, "No substitute appliance is shown. Exact product imagery and permitted input assets are still required.", (56, 398), FONT, 31, "#bbc6be", 33)
            if shot["text_overlay"]:
                draw.text((56, 615), "PLANNED END TITLE", font=SMALL, fill="#e4c798")
                lines(draw, shot["text_overlay"], (56, 650), FONT, 31, "#f5f2e9", 34)
            draw.text((28, 854), "PLACEHOLDER / NOT GENERATED PRODUCT MEDIA", font=SMALL, fill="#e4c798")
        if sid == "S01":
            draw.text((28, 884), shot["text_overlay"], font=FONT, fill="#f5f2e9")
        else:
            draw.text((28, 884), title, font=FONT, fill="#f5f2e9")
        lines(draw, note, (28, 930), SMALL, 51, "#bbc6be", 24)
        frame = ROOT / f"{sid}-preview.png"
        image.save(frame)
        segment = ROOT / f"{sid}-preview.mp4"
        duration = shot["end_s"] - shot["start_s"]
        run(["ffmpeg", "-v", "error", "-n", "-loop", "1", "-framerate", "24", "-i", str(frame),
             "-t", str(duration), "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "20",
             "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(segment)])
        frames.append((frame, segment))
        records.append({"shot_id": sid, "start_s": shot["start_s"], "end_s": shot["end_s"],
                        "asset_state": "generated_still_only" if asset else "missing_product_asset_placeholder",
                        "source_keyframe": asset, "preview_frame": frame.name,
                        "source_keyframe_sha256": hashlib.sha256((PREPRODUCTION / asset).read_bytes()).hexdigest() if asset else None})
    concat = ROOT / "segments.txt"
    with concat.open("x") as target:
        target.write("\n".join(f"file '{segment.name}'" for _, segment in frames) + "\n")
    run(["ffmpeg", "-v", "error", "-n", "-f", "concat", "-safe", "1", "-i", str(concat),
         "-c", "copy", "-movflags", "+faststart", str(output_video)])
    sheet = Image.new("RGB", (WIDTH, HEIGHT), "#151b19")
    for i, (frame, _) in enumerate(frames):
        with Image.open(frame) as tile:
            tile = tile.resize((144, 256), Image.Resampling.LANCZOS)
            sheet.paste(tile, ((i % 4) * 144, (i // 4) * 256 + 205))
    sheet_draw = ImageDraw.Draw(sheet)
    lines(sheet_draw, "Evening bottle routine", (28, 40), TITLE, 28, "#f5f2e9", 42)
    lines(sheet_draw, "30-second timing preview: 3 still-image slots, 5 product placeholders", (28, 120), FONT, 39, "#e4c798", 32)
    lines(sheet_draw, "Silent. No generated motion. No product shot has been completed. Original-image AI markings remain visible.", (28, 770), FONT, 38, "#bbc6be", 34)
    sheet_path = ROOT / "preview-contact-sheet.jpg"
    sheet.save(sheet_path, quality=92)
    result = {
        "artifact_type": "partial_storyboard_timing_preview", "storyboard_sha256": hashlib.sha256(STORYBOARD.read_bytes()).hexdigest(),
        "video_file": output_video.name, "video_sha256": hashlib.sha256(output_video.read_bytes()).hexdigest(),
        "video_bytes": output_video.stat().st_size, "duration_seconds": 30,
        "dimensions": [WIDTH, HEIGHT], "fps": 24, "audio": "none_no_track",
        "generated_still_slots": 3, "generated_still_seconds": 10,
        "missing_product_slots": 5, "missing_product_seconds": 20, "generated_motion_seconds": 0,
        "source_media_reused": False, "original_ai_markings_removed": False,
        "commercial_or_platform_approval": False, "shots": records,
        "limitations": ["Static-keyframe timing only", "Product frames are explicit placeholder cards",
                        "S01 is an opening pose rather than completed pouring", "Countertop continuity needs revision",
                        "Music is not selected or licensed; preview intentionally has no audio", "Model review is not human visual inspection"],
    }
    with (ROOT / "preview-receipt.json").open("x") as target:
        json.dump(result, target, indent=2)
    print(json.dumps({key: value for key, value in result.items() if key != "shots"}, indent=2))


if __name__ == "__main__":
    main()
