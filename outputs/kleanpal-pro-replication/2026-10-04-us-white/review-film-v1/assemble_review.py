import hashlib
import json
import pathlib
import subprocess

from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent
WORK = ROOT.parent
WIDTH, HEIGHT, FPS = 1080, 1920, 24
FONT = ImageFont.load_default(size=31)
SMALL = ImageFont.load_default(size=24)
TITLE = ImageFont.load_default(size=36)
TEXT_MEASUREMENTS = []


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(args):
    return subprocess.run(args, check=True, capture_output=True, timeout=180)


def text(draw, value, x, y, font, max_width, line_height, fill):
    words = value.split()
    line = ""
    for word in words + [None]:
        candidate = (line + " " + word).strip() if word is not None else ""
        if word is not None and font.getlength(candidate) <= max_width:
            line = candidate
            continue
        if line:
            bounds = draw.textbbox((x, y), line, font=font)
            if bounds[2] > WIDTH - 24 or bounds[3] > HEIGHT - 24:
                raise ValueError("rendered_text_out_of_bounds")
            draw.text((x, y), line, font=font, fill=fill)
            TEXT_MEASUREMENTS.append({"text":line, "bounds":list(bounds)})
            y += line_height
        line = word or ""
    return y


def main():
    selection_path = ROOT / "selected-takes.json"
    selection = json.loads(selection_path.read_bytes())
    board = json.loads((WORK / "storyboard-silent-v1.json").read_bytes())
    if (ROOT / "assembly-receipt.json").exists():
        raise ValueError("existing_assembly_preserved")
    if selection["storyboard_sha256"] != sha((WORK / "storyboard-silent-v1.json").read_bytes()):
        raise ValueError("storyboard_drift")
    shot_map = {s["id"]:s for s in board["shots"]}
    segments = {}
    records = []
    for shot_id, take in selection["takes"].items():
        shot = shot_map[shot_id]
        source = (WORK / take["file"]).resolve()
        if not source.is_relative_to(WORK.resolve()) or sha(source.read_bytes()) != take["sha256"]:
            raise ValueError("source_changed")
        duration = shot["end_s"] - shot["start_s"]
        overlay = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        draw.rectangle((0, 0, WIDTH, 168), fill="#151b19")
        draw.rectangle((0, 1690, WIDTH, HEIGHT), fill="#151b19")
        text(draw, "AI RECONSTRUCTION / LOCAL REVIEW ONLY", 40, 28, SMALL, 1000, 31, "#e4c798")
        text(draw, shot_id + " / " + take["review_label"], 40, 80, FONT, 1000, 38, "#f5f2e9")
        caption = shot["text_overlay"]
        bottom = 1710
        if caption:
            bottom = text(draw, caption, 40, bottom, TITLE, 1000, 43, "#f5f2e9") + 8
        text(draw, take["visible_limit_note"], 40, bottom, SMALL, 1000, 32, "#bbc6be")
        overlay_path = ROOT / (shot_id + "-review-overlay.png")
        overlay.save(overlay_path)
        output = ROOT / (shot_id + ".mp4")
        graph = "[0:v]fps=24,scale=832:1480:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:185:color=0x151b19,setsar=1[base];[base][1:v]overlay=0:0:format=auto,format=yuv420p[out]"
        command = ["ffmpeg", "-v", "error", "-n"]
        if take["kind"] == "still_hold":
            command += ["-loop", "1", "-framerate", str(FPS), "-i", str(source)]
        else:
            command += ["-ss", str(take["start_s"]), "-i", str(source)]
        command += ["-loop", "1", "-i", str(overlay_path), "-filter_complex", graph, "-map", "[out]",
                    "-t", str(duration), "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "19",
                    "-movflags", "+faststart", str(output)]
        run(command)
        segments[shot_id] = output
        records.append({"shot":shot_id, "source":take["file"], "source_sha256":take["sha256"],
                        "selection_kind":take["kind"], "start_in_source_s":take.get("start_s",0),
                        "edit_duration_s":duration, "segment_sha256":sha(output.read_bytes()),
                        "remaining_limits":take["visible_limit_note"]})
    music = WORK / selection["music"]["file"]
    if sha(music.read_bytes()) != selection["music"]["sha256"]:
        raise ValueError("music_changed")
    outputs = []
    orders = {"variant":board["draft_experiment"]["variant_order"], "control":board["draft_experiment"]["control_order"]}
    for name, order in orders.items():
        if set(order) != set(segments) or len(order) != len(segments):
            raise ValueError("order_coverage_mismatch")
        concat = ROOT / (name + "-segments.txt")
        with concat.open("x") as handle:
            handle.write("\n".join("file '" + segments[sid].name + "'" for sid in order) + "\n")
        silent = ROOT / (name + "-silent.mp4")
        output = ROOT / ("kleanpal-" + name + "-review.mp4")
        run(["ffmpeg", "-v", "error", "-n", "-f", "concat", "-safe", "1", "-i", str(concat), "-c", "copy", str(silent)])
        run(["ffmpeg", "-v", "error", "-n", "-i", str(silent), "-i", str(music),
             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
             "-af", "volume=0.55,afade=t=out:st=29:d=1", "-t", "30", "-movflags", "+faststart", str(output)])
        outputs.append({"role":name,"file":output.name,"sha256":sha(output.read_bytes()),"bytes":output.stat().st_size,"shot_order":order})
    record = {"artifact_type":"local_fact_bound_review_edit", "selection_sha256":sha(selection_path.read_bytes()),
              "outputs":outputs, "segments":records, "duration_seconds":30, "resolution":[WIDTH,HEIGHT],
              "fps":FPS, "same_shot_bytes_control_variant":True, "changed_dimension":"shot_block_order_only",
              "voiceover":False, "music_source":selection["music"], "source_ai_marks_preserved_by_full_frame_fit":True,
              "official_scene_people_or_music_copied":False,
              "product_placeholder_seconds":sum(shot_map[s]["end_s"]-shot_map[s]["start_s"] for s,t in selection["takes"].items() if t["kind"]=="placeholder"),
              "still_hold_seconds":sum(shot_map[s]["end_s"]-shot_map[s]["start_s"] for s,t in selection["takes"].items() if t["kind"]=="still_hold"),
              "screening_status":"pending_final_review", "commercial_approval":False, "publication_authorized":False,
              "human_visual_review":"not_performed", "source_licence_status":"user_directed_local_use_not_independent_commercial_licence",
              "text_measurements":TEXT_MEASUREMENTS}
    with (ROOT / "assembly-receipt.json").open("x") as output:
        json.dump(record, output, ensure_ascii=False, indent=2)
    print(json.dumps({k:v for k,v in record.items() if k not in ("segments","text_measurements")},indent=2))


if __name__ == "__main__":
    main()
