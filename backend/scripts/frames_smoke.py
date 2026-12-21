"""One-command check of the on-screen frame stage.

Run it from the `backend/` directory:

    python scripts/frames_smoke.py --url "https://www.youtube.com/watch?v=XXXXXXXXXXX"

or against a local video file (no network, no yt-dlp):

    python scripts/frames_smoke.py --video /path/to/lecture.mp4

It downloads (or opens) the video, extracts frames the way the pipeline does,
transcribes them with the vision model when a GEMINI_API_KEY is available, and
writes a `preview.html` you can open in a browser. It prints timings, frame
counts and the vision token usage for that lecture, so the cost of the stage on
real content is measured rather than guessed.

Nothing is written into the app's frame cache: the run uses its own output
directory (default ./frames_demo).
"""

from __future__ import annotations

import argparse
import html
import os
import shutil
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Smoke-test the on-screen frame stage.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--url", help="YouTube URL of a lecture")
    source.add_argument("--video", help="Path to a local video file")
    parser.add_argument("--out", default="frames_demo", help="Output directory (default: ./frames_demo)")
    parser.add_argument("--max-frames", type=int, default=None, help="Override FRAME_NOTES_MAX_FRAMES")
    parser.add_argument("--threshold", type=float, default=None, help="Override FRAME_NOTES_SCENE_THRESHOLD")
    parser.add_argument("--interval", type=float, default=None, help="Override FRAME_NOTES_MIN_INTERVAL_SECONDS")
    parser.add_argument("--height", type=int, default=None, help="Override FRAME_NOTES_VIDEO_HEIGHT")
    parser.add_argument("--no-vision", action="store_true", help="Extract frames only; skip the vision calls")
    return parser.parse_args()


def _apply_env(args: argparse.Namespace) -> None:
    os.environ["FRAME_NOTES_ENABLED"] = "true"
    if args.max_frames is not None:
        os.environ["FRAME_NOTES_MAX_FRAMES"] = str(args.max_frames)
    if args.threshold is not None:
        os.environ["FRAME_NOTES_SCENE_THRESHOLD"] = str(args.threshold)
    if args.interval is not None:
        os.environ["FRAME_NOTES_MIN_INTERVAL_SECONDS"] = str(args.interval)
    if args.height is not None:
        os.environ["FRAME_NOTES_VIDEO_HEIGHT"] = str(args.height)


def _check_ffmpeg(frames_module) -> None:
    try:
        exe = frames_module._ffmpeg_exe()
    except RuntimeError as exc:
        print(f"\n{exc}\n")
        raise SystemExit(2)
    print(f"ffmpeg: {exe}")


def _preview_html(records, title: str) -> str:
    rows = []
    for record in records:
        badge = record.get("kind") if record.get("has_diagram") else "text only"
        # Always show the extracted frame so the sampler itself can be judged,
        # plus the cropped drawing when one was produced.
        image_tag = f'<img src="{html.escape(record["file"])}" alt="frame {record["index"]}">'
        if record.get("image") and record["image"] != record["file"]:
            image_tag += f'<p class="file">crop: {html.escape(record["image"])}</p>'
            image_tag += f'<img src="{html.escape(record["image"])}" alt="cropped diagram {record["index"]}">'
        rows.append(
            "<section class='frame'>"
            f"<h2>{html.escape(record['time'])} <span class='badge'>{html.escape(str(badge))}</span></h2>"
            f"<p class='file'>{html.escape(record['file'])}</p>"
            f"{image_tag}"
            f"<pre>{html.escape((record.get('text') or '(no text read)')[:1200])}</pre>"
            "</section>"
        )
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Frame smoke test — {html.escape(title)}</title>
<style>
 body {{ font-family: system-ui, sans-serif; margin: 24px; background: #f8fafc; color: #0f172a; }}
 h1 {{ font-size: 18px; }}
 section.frame {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 14px; margin: 14px 0; }}
 h2 {{ font-size: 15px; margin: 0 0 6px; }}
 .badge {{ font-size: 11px; background: #eef2ff; color: #4338ca; border-radius: 999px; padding: 2px 8px; vertical-align: middle; }}
 .file {{ color: #64748b; font-size: 12px; margin: 0 0 8px; }}
 img {{ max-width: 100%; border: 1px solid #cbd5e1; border-radius: 8px; }}
 pre {{ white-space: pre-wrap; font-size: 12px; background: #f1f5f9; padding: 10px; border-radius: 8px; }}
</style></head>
<body>
<h1>Frame smoke test — {html.escape(title)}</h1>
<p>{len(records)} frame(s). Diagrams are the images that would be embedded in the notes.</p>
{''.join(rows)}
</body></html>
"""


def main() -> int:
    args = _parse_args()
    _apply_env(args)

    from services import frames as frames_module  # imported after env overrides

    _check_ffmpeg(frames_module)

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = out_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)

    started = time.time()
    if args.video:
        source = Path(args.video).resolve()
        if not source.exists():
            print(f"Video not found: {source}")
            return 2
        video_path = work_dir / source.name
        shutil.copyfile(source, video_path)
        label = source.name
    else:
        from services.transcript import extract_video_id

        vid = extract_video_id(args.url)
        label = f"YouTube {vid}"
        print(f"Downloading {vid} (max {frames_module.FRAME_NOTES_VIDEO_HEIGHT}p)...")
        video_path = frames_module._download_video(vid, work_dir)

    download_done = time.time()
    print(f"Video ready in {download_done - started:.1f}s: {video_path.name} "
          f"({video_path.stat().st_size / (1024 * 1024):.1f} MB)")

    frames = frames_module.collect_frames(video_path, work_dir)
    extract_done = time.time()
    print(f"Extracted {len(frames)} frame(s) in {extract_done - download_done:.1f}s")

    transcriptions = {}
    usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
    if args.no_vision:
        print("Vision skipped (--no-vision).")
    elif not os.getenv("GEMINI_API_KEY"):
        print("Vision skipped: no GEMINI_API_KEY in the environment.")
    else:
        print(f"Transcribing {len(frames)} frame(s) with {frames_module.FRAME_NOTES_MODEL}...")
        items, usage = frames_module.transcribe_frames([path for path, _ in frames])
        transcriptions = {item["batch_index"]: item for item in items}
        print(f"Vision done in {time.time() - extract_done:.1f}s: "
              f"{usage['calls']} call(s), {usage['input_tokens']} input tokens, "
              f"{usage['output_tokens']} output tokens")

    records = []
    for index, (path, seconds) in enumerate(frames):
        vision = transcriptions.get(index, {})
        stored = out_dir / f"frame_{index:04d}.jpg"
        if not stored.exists():
            shutil.copyfile(path, stored)
        record = {
            "index": index,
            "seconds": seconds,
            "time": frames_module.format_clock(seconds),
            "file": stored.name,
            "text": vision.get("text", ""),
            "has_diagram": bool(vision.get("has_diagram")),
            "kind": vision.get("kind", "none"),
            "image": stored.name if vision.get("has_diagram") else None,
        }
        if (
            record["has_diagram"]
            and frames_module.FRAME_NOTES_CROP
            and frames_module.crop_box_is_useful(vision.get("box"))
        ):
            cropped = frames_module.crop_frame(path, out_dir / f"frame_{index:04d}_crop.jpg", vision["box"])
            if cropped is not None:
                record["image"] = cropped.name
                record["cropped"] = True
        records.append(record)

    preview = out_dir / "preview.html"
    preview.write_text(_preview_html(records, label), encoding="utf-8")

    diagrams = [record for record in records if record["has_diagram"]]
    print("")
    print(f"Frames: {len(records)}  |  with a diagram/table/figure: {len(diagrams)}")
    print(f"Total time: {time.time() - started:.1f}s")
    print(f"Preview: {preview}")
    if not args.no_vision and os.getenv("GEMINI_API_KEY"):
        per_frame = (usage["input_tokens"] / len(records)) if records else 0
        print(f"Average input tokens per frame: {per_frame:.0f}")
    print("")
    print("To see them inside the app: set FRAME_NOTES_ENABLED=true in backend/.env and "
          "regenerate one lecture with Force fresh AI regeneration.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
