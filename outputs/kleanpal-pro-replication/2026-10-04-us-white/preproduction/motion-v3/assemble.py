import hashlib
import json
import pathlib
import subprocess
import textwrap

from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent
PRE = ROOT.parent
VOD = PRE / "vod-v1"
CORRECTIONS = PRE / "correction-v3"
BOARD_ROOT = PRE.parent
FPS = 24
FONT = ImageFont.load_default(size=36)
SMALL = ImageFont.load_default(size=26)
TAKES = {
    "S01": {"start": 1, "duration": 2, "title": "Evening bottle routine", "note": "Countertop correction candidate. Bottle not fully emptied; source AI mark retained."},
    "S06": {"start": 0, "duration": 4, "title": "Return the hand towel", "note": "AI-generated motion; minor cloth stiffness. Not a product-effect demonstration."},
    "S07": {"start": 0, "duration": 4, "title": "Continue the evening routine", "note": "REVISED ACTION: book already open. Minor finger / scene drift remains."},
}


def run(args):
    return subprocess.run(args, check=True, capture_output=True, timeout=120)


def multiline(draw, text, x, y, font, width, spacing, fill):
    for line in textwrap.wrap(text, width):
        draw.text((x, y), line, fill=fill, font=font)
        y += spacing


def main():
    output = ROOT / "motion-preview-v3.mp4"
    if output.exists():
        raise ValueError("existing_preview_preserved")
    board = json.loads((BOARD_ROOT / "storyboard-silent-v1.json").read_bytes())
    segments = []
    dynamic_segments = []
    entries = []
    for shot in board["shots"]:
        sid = shot["id"]
        segment = ROOT / f"{sid}.mp4"
        duration = shot["end_s"] - shot["start_s"]
        if sid in TAKES:
            take = TAKES[sid]
            if sid == "S01":
                source = CORRECTIONS / "S01-corrected.mp4"
                terminal = json.loads((CORRECTIONS / "S01-video-terminal.json").read_bytes())
            elif sid == "S07":
                source = CORRECTIONS / "S07-rest-corrected.mp4"
                terminal = json.loads((CORRECTIONS / "S07-rest-terminal.json").read_bytes())
            else:
                source = VOD / f"{sid}-generated.mp4"
                terminal = json.loads((VOD / f"{sid}-terminal.json").read_bytes())
            if hashlib.sha256(source.read_bytes()).hexdigest() != terminal["artifact"]["sha256"]:
                raise ValueError("generated_source_changed")
            assert take["duration"] == duration
            overlay = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            draw.rectangle((0, 0, 1080, 170), fill=(21, 27, 25, 255))
            draw.rectangle((0, 1680, 1080, 1920), fill=(21, 27, 25, 255))
            draw.text((44, 32), "PARTIAL MOTION PREVIEW / NOT A FINISHED AD", font=SMALL, fill="#e4c798")
            draw.text((44, 85), f"{sid}   {shot['start_s']:02d}-{shot['end_s']:02d}s", font=FONT, fill="#f5f2e9")
            draw.text((44, 1700), take["title"], font=FONT, fill="#f5f2e9")
            multiline(draw, take["note"], 44, 1760, SMALL, 70, 36, "#bbc6be")
            overlay_path = ROOT / f"{sid}-overlay.png"
            overlay.save(overlay_path)
            graph = "[0:v]fps=24,scale=832:1480:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:185:color=0x151b19,setsar=1[base];[base][1:v]overlay=0:0:format=auto,format=yuv420p[out]"
            run(["ffmpeg", "-v", "error", "-n", "-ss", str(take["start"]), "-i", str(source),
                 "-loop", "1", "-i", str(overlay_path), "-filter_complex", graph, "-map", "[out]",
                 "-t", str(duration), "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "20",
                 "-movflags", "+faststart", str(segment)])
            dynamic_segments.append(segment)
            entries.append({"shot": sid, "start_s": shot["start_s"], "end_s": shot["end_s"],
                            "state": "generated_motion_with_review_limits", "source": str(source.relative_to(PRE)),
                            "source_sha256": terminal["artifact"]["sha256"], "source_range_seconds": [take["start"], take["start"] + duration],
                            "known_limit": take["note"]})
        else:
            source = PRE / "timing-v1" / f"{sid}-preview.png"
            run(["ffmpeg", "-v", "error", "-n", "-loop", "1", "-framerate", "24", "-i", str(source),
                 "-vf", "scale=1080:1920,setsar=1", "-t", str(duration), "-an", "-c:v", "libx264",
                 "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p", str(segment)])
            entries.append({"shot": sid, "start_s": shot["start_s"], "end_s": shot["end_s"],
                            "state": "explicit_placeholder_no_product_media", "source": str(source.relative_to(PRE)),
                            "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
        segments.append(segment)
    for list_name, group, total, destination in (
        ("full-list.txt", segments, 30, output),
        ("dynamic-list.txt", dynamic_segments, 10, ROOT / "generated-lifestyle-scenes.mp4"),
    ):
        listing = ROOT / list_name
        with listing.open("x") as target:
            target.write("\n".join(f"file '{segment.name}'" for segment in group) + "\n")
        silent = ROOT / (list_name.replace(".txt", "-silent.mp4"))
        run(["ffmpeg", "-v", "error", "-n", "-f", "concat", "-safe", "1", "-i", str(listing), "-c", "copy", str(silent)])
        run(["ffmpeg", "-v", "error", "-n", "-i", str(silent), "-i", str(VOD / "original-evening-bed.wav"),
             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
             "-af", f"volume=0.55,afade=t=out:st={total-1}:d=1", "-t", str(total), "-movflags", "+faststart", str(destination)])
    record = {
        "artifact_type": "partial_motion_preview", "version": 3,
        "storyboard_sha256": hashlib.sha256((BOARD_ROOT / "storyboard-silent-v1.json").read_bytes()).hexdigest(),
        "full_preview": {"file": output.name, "sha256": hashlib.sha256(output.read_bytes()).hexdigest(), "duration_seconds": 30},
        "lifestyle_reel": {"file": "generated-lifestyle-scenes.mp4", "sha256": hashlib.sha256((ROOT / "generated-lifestyle-scenes.mp4").read_bytes()).hexdigest(), "duration_seconds": 10,
                           "note": "Shot labels retain positions in full 30-second storyboard, not reel times."},
        "resolution": [1080, 1920], "fps": FPS,
        "generated_motion_seconds_used": 10, "product_placeholder_seconds": 20,
        "raw_vod_clips": 3, "music": {"source": "vod-v1/original-evening-bed.wav", "origin": "local_original_synthesis", "speech": "none"},
        "ai_source_markings_retained": True,
        "rendered_product_shots": 0,
        "shot_action_revision_ref": "correction-v3/S07-action-revision.json",
        "original_storyboard_unchanged": True,
        "action_revision_user_review": "pending",
        "known_limits": ["Countertop video reviews conflict; isolated review reports matching wood", "S01 does not empty the bottle by clip end", "S07 action revised to resting hand; fingertip and scene drift remain", "S06 minor cloth stiffness retained", "No product action or exact target product is shown", "No human visual/auditory acceptance"],
        "source_product_media_reused": False, "publication_ready": False, "shots": entries,
    }
    with (ROOT / "motion-preview-receipt.json").open("x") as target:
        json.dump(record, target, indent=2)
    print(json.dumps({k:v for k,v in record.items() if k != "shots"}, indent=2))


if __name__ == "__main__":
    main()
