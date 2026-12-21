"""Generate study notes for one lecture without the web app.

    cd backend
    python scripts/make_notes.py "https://youtu.be/XXXXXXXXXXX"

or from local files, with no network at all:

    python scripts/make_notes.py --video lecture.mp4 --captions lecture.srt

It runs the same stages the background worker runs — transcript, extractive
notes, optional on-screen frames, study pack, PDF — using the key and settings
already in `backend/.env`, and writes everything to `notes_out/`:

    notes_out/<video_id>.md     the notes exactly as the app would show them
    notes_out/<video_id>.json   the structured study pack
    notes_out/<video_id>.pdf    the PDF (skip with --no-pdf)

No server, no database, no browser. On-screen frames are used when
`FRAME_NOTES_ENABLED` is set in the environment or `--frames` is passed;
otherwise the run is notes-only. The summary prints the timestamp audit and the
path of every frame that was embedded, so the output can be checked from the
terminal.

Local captions may be .srt, .vtt or a plain transcript. A plain transcript has
no times, so timestamps stay ungrounded rather than guessed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Read backend/.env explicitly so the CLI works from any directory, not only
# from inside backend/. A real environment variable still wins over the file.
from dotenv import load_dotenv

load_dotenv(BACKEND_DIR / ".env")


def _verbatim_overview(transcript_text: str, max_words: int = 40):
    """The lecturer's opening words, taken from the captions, not from the model.

    A model watching the video mishears names ("Gatesh" for "Gate Smashers").
    The Overview is the only verbatim line on the page, so when captions exist it
    comes from them, with the cue it starts on.
    """
    from utils.notes_grounding import transcript_index

    chunks = []
    cue = ""
    for seconds, text in transcript_index(transcript_text):
        line = " ".join(str(text).split())
        if not line:
            continue
        if re.search(r"(?i)\b(subscribe|bell button|share with your friends|my channel)\b", line):
            continue
        if not chunks:
            minutes, secs = divmod(int(seconds), 60)
            cue = f"[{minutes:02d}:{secs:02d}]"
        chunks.append(line)
        if len(" ".join(chunks).split()) >= max_words or len(chunks) >= 2:
            break
    quote = " ".join(chunks).strip()
    return f"{quote} {cue}".strip() if quote else ""


def _replace_overview(notes_md: str, quote: str) -> str:
    """Puts a verbatim quote in the Overview block, keeping the heading."""
    pattern = re.compile(
        r"(###\s*\U0001F4CC?\s*Overview\s*\n+)(?:>.*?)(?=\n\s*\n|\n## )", re.DOTALL
    )
    if not quote or not pattern.search(notes_md):
        return notes_md
    return pattern.sub(lambda match: match.group(1) + "> " + quote + "\n\n", notes_md, count=1)


def _local_video_id(path: Path) -> str:
    """A stable 11-character id for a local file, shaped like a YouTube id."""
    import hashlib

    digest = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:6]
    return f"local{digest}"


def build_notes(
    url: Optional[str] = None,
    video_url: Optional[str] = None,
    *,
    out_dir: Path,
    video_path: Optional[Path] = None,
    captions_path: Optional[Path] = None,
    use_frames: Optional[bool] = None,
    make_pdf: bool = True,
    mode: str = "written",
    written_quiz: bool = False,
    log=print,
) -> Dict[str, Any]:
    """Runs the pipeline once and returns a summary dict (also used by tests)."""
    from config import OUTPUT_DIR
    from services import frames as frames_service
    from services.ai import generate_notes
    from services.transcript import (
        extract_video_id,
        get_transcript,
        page_budget,
        parse_local_captions,
    )
    from utils.lecture_identity import (
        stamp_study_pack_identity,
        validate_study_pack_identity,
    )
    from utils.lecture_diagram import extract_diagram_spec
    from utils.study_pack import parse_notes_to_study_pack, resnap_note_cues

    # `--frames` forces the stage on for this run without editing .env.
    if use_frames is True:
        frames_service.FRAME_NOTES_ENABLED = True

    started = time.time()
    video_notes_result: Optional[Dict[str, Any]] = None
    video_fallback: Optional[str] = None
    generation_metadata: Dict[str, Any] = {}

    if video_url:
        from services.video_notes import generate_video_notes

        log(f"[1/5] Video: {video_url} (the model watches the lecture)")
        transcript_segments: List[Dict[str, Any]] = []
        transcript_text = ""
        duration = 0.0
        if captions_path is not None:
            transcript_text, duration, transcript_segments = parse_local_captions(captions_path)
            log(
                f"      captions for grounding: {len(transcript_text)} characters, "
                f"{len(transcript_segments)} cues"
            )
        try:
            video_notes_result = generate_video_notes(
                video_url, metadata=generation_metadata
            )
            log(
                f"      model: {video_notes_result['model']}, "
                f"{len(video_notes_result['visuals'])} visual(s) reported"
            )
        except Exception as video_error:  # noqa: BLE001 - fall back, never fake it
            video_fallback = f"{type(video_error).__name__}: {video_error}"
            log(f"      video notes failed: {video_fallback[:200]}")
            if captions_path is None:
                raise
            log("      falling back to the caption path")
        if video_notes_result is not None and transcript_text:
            quote = _verbatim_overview(transcript_text)
            if quote:
                video_notes_result["notes_md"] = _replace_overview(
                    video_notes_result["notes_md"], quote
                )
        video_id = extract_video_id(video_url)
        target_pages = page_budget(duration) if duration else "2-4 pages"
        video_metadata = {"source_title": "", "channel": "", "source_url": video_url}
    elif captions_path is not None:
        captions_path = Path(captions_path)
        if not captions_path.exists():
            raise FileNotFoundError(f"Captions not found: {captions_path}")
        video_id = _local_video_id(video_path) if video_path else _local_video_id(captions_path)
        log(f"[1/5] Transcript: local captions {captions_path.name}")
        transcript_text, duration, transcript_segments = parse_local_captions(captions_path)
        target_pages = page_budget(duration)
        video_metadata = {
            "source_title": Path(video_path or captions_path).stem,
            "channel": "",
        }
        if not transcript_segments:
            log("      no timestamps in this caption file: timestamps will stay ungrounded")
    elif url:
        video_id = extract_video_id(url)
        log(f"[1/5] Transcript: {video_id}")
        transcript_res = get_transcript(url)
        transcript_text, target_pages, transcript_video_id, duration = transcript_res[:4]
        video_metadata = transcript_res[4] if len(transcript_res) >= 5 and isinstance(transcript_res[4], dict) else {}
        transcript_segments = transcript_res[5] if len(transcript_res) >= 6 and isinstance(transcript_res[5], list) else []
        if transcript_video_id != video_id:
            raise RuntimeError(
                f"Transcript came back for {transcript_video_id!r}, expected {video_id!r}."
            )
    else:
        raise ValueError("Pass a YouTube URL, or --video with --captions.")

    log(
        f"      {len(transcript_text)} characters, {duration:.0f}s, "
        f"{len(transcript_segments)} timed segments"
    )

    log("[2/5] Notes: calling the model")
    if video_notes_result is not None:
        notes = video_notes_result["notes_md"]
    else:
        notes = generate_notes(
            transcript_text, target_pages, metadata=generation_metadata, mode=mode
        )
    notes_mode = str(generation_metadata.get("notes_mode") or mode)
    grounding = generation_metadata.get("grounding_audit") or {}
    if grounding:
        log(
            f"      grounding: {grounding.get('points_grounded')}/"
            f"{grounding.get('points_total')} points checked against the transcript, "
            f"{grounding.get('defect_count', 0)} defect(s)"
        )
    degraded = bool(generation_metadata.get("degraded"))
    if degraded:
        log(f"      DEGRADED: {generation_metadata.get('degraded_reason')}")
    else:
        log(f"      model: {generation_metadata.get('model_name_used')}")

    frame_placements: List[Dict[str, Any]] = []
    no_video_for_frames = video_path is None and captions_path is not None
    if no_video_for_frames and use_frames is not False and frames_service.frames_enabled():
        log("[3/5] Frames: skipped, no video file was given (--video adds the on-screen slides)")
    if use_frames is not False and frames_service.frames_enabled() and not no_video_for_frames:
        log("[3/5] Frames: capturing on-screen slides and diagrams")
        try:
            if video_path is not None:
                frame_records = frames_service.prepare_local(video_id, Path(video_path), duration)
            else:
                frame_records = frames_service.prepare(video_id, duration)
            notes, frame_placements = frames_service.insert_into_notes(notes, frame_records, video_id)
            log(
                f"      {len(frame_records)} frame(s) read, "
                f"{len(frame_placements)} diagram(s) embedded"
            )
        except Exception as frame_error:  # noqa: BLE001 - frames must never block the notes
            log(f"      frames skipped: {frame_error}")
    else:
        reason = "--no-frames" if use_frames is False else "FRAME_NOTES_ENABLED is off (pass --frames to force it)"
        log(f"[3/5] Frames: skipped ({reason})")

    log("[4/5] Study pack: parsing notes, timestamps, quiz, flashcards")
    extracted = extract_diagram_spec(notes)
    if video_notes_result is not None and not extracted.get("spec"):
        from services.video_notes import diagram_from_visuals

        drawn = diagram_from_visuals(video_notes_result["visuals"])
        if drawn:
            extracted["spec"] = drawn
    notes = extracted["notes_md"]
    notes = resnap_note_cues(notes, transcript_segments)
    study_pack = parse_notes_to_study_pack(
        notes,
        video_id,
        duration=duration,
        transcript_text=transcript_text,
        transcript_segments=transcript_segments,
        metadata=video_metadata,
        strict_timestamps=True,
    )
    if extracted.get("spec"):
        study_pack["lecture_diagram"] = extracted["spec"]
    # The written quiz is opt-in: the old deterministic builder stays the default.
    if written_quiz and study_pack.get("topics"):
        try:
            from services.ai import _generate_with_fallback
            from utils.quiz_writer import build_written_quiz

            quiz_result = build_written_quiz(study_pack, _generate_with_fallback)
            audit_q = quiz_result.get("audit") or {}
            log(
                f"      quiz: {len(quiz_result.get('questions') or [])} written question(s), "
                f"{audit_q.get('defect_count', 0)} defect(s), "
                f"{audit_q.get('dropped', 0)} dropped"
            )
            if audit_q.get("defect_count"):
                raise RuntimeError(f"quiz audit found {audit_q['defect_count']} defect(s)")
        except Exception as quiz_error:  # noqa: BLE001 - the notes must still ship
            log(f"      written quiz skipped: {quiz_error}")
    if video_notes_result is not None and not transcript_segments:
        # No captions: the cues come from the model watching the video, so there
        # are no caption boundaries to check them against. Say that plainly
        # instead of reporting every topic as ungrounded.
        raw_audit = study_pack.get("timestamp_audit") or {}
        study_pack["timestamp_audit"] = {
            "mode": "video_no_captions",
            "checked": False,
            "note": (
                "no captions were supplied: cue times come from the model watching the "
                "video and were not checked against caption boundaries"
            ),
            "topics_total": raw_audit.get("topics_total", 0),
            "points_total": raw_audit.get("points_total", 0),
            "points_with_cue": raw_audit.get("points_with_cue", 0),
            "points_without_cue": raw_audit.get("points_without_cue", 0),
            "topics_grounded": None,
            "ungrounded_topics": [],
            "points_off_boundary": None,
        }
    if video_notes_result is not None:
        study_pack["visual_report"] = video_notes_result["visuals"]
        study_pack["video_usage"] = video_notes_result["usage"]
        if video_fallback:
            study_pack["video_fallback"] = video_fallback
    study_pack["notes_mode"] = notes_mode
    study_pack["prompt_version"] = generation_metadata.get("prompt_version")
    if grounding:
        study_pack["grounding_audit"] = grounding
    if video_notes_result is not None and transcript_text:
        # The video run gets the same grounding check, against the captions.
        from utils.notes_grounding import audit_written_notes

        video_audit = audit_written_notes(
            study_pack.get("notes_markdown") or notes, transcript_text
        )
        study_pack["grounding_audit"] = video_audit
        grounding = video_audit
    study_pack = stamp_study_pack_identity(study_pack, video_id, transcript_text)
    try:
        from main import repair_study_pack_timestamps

        study_pack = repair_study_pack_timestamps(study_pack, video_id)
    except Exception as repair_error:  # noqa: BLE001 - repair is an upgrade, not a requirement
        log(f"      timestamp repair skipped: {repair_error}")
    validate_study_pack_identity(study_pack, video_id, require_provenance=True)
    if frame_placements:
        study_pack["frames"] = frame_placements

    out_dir.mkdir(parents=True, exist_ok=True)
    markdown_path = out_dir / f"{video_id}.md"
    markdown_path.write_text(study_pack.get("notes_markdown") or notes, encoding="utf-8")
    json_path = out_dir / f"{video_id}.json"
    json_path.write_text(json.dumps(study_pack, indent=2), encoding="utf-8")

    pdf_path: Optional[Path] = None
    if make_pdf:
        log("[5/5] PDF: rendering")
        try:
            from services.pdf import generate_pdf

            pdf_path = out_dir / f"{video_id}.pdf"
            if frame_placements:
                generate_pdf(
                    study_pack.get("notes_markdown") or notes,
                    str(pdf_path),
                    image_resolver=frames_service.image_resolver_for_pdf,
                    study_pack=study_pack,
                )
            else:
                generate_pdf(
                    study_pack.get("notes_markdown") or notes,
                    str(pdf_path),
                    study_pack=study_pack,
                )
        except Exception as pdf_error:  # noqa: BLE001 - notes are still useful without the PDF
            pdf_path = None
            # CalledProcessError carries the whole renderer script; only the
            # last line of its stderr says anything useful.
            detail = getattr(pdf_error, "stderr", None) or str(pdf_error)
            lines = [line.strip() for line in str(detail).splitlines() if line.strip()]
            chosen = next(
                (line for line in reversed(lines) if re.search(r"[A-Za-z_.]*Error: ", line)),
                lines[-1] if lines else type(pdf_error).__name__,
            )
            log(f"      PDF failed: {chosen[:200]}")
            log("      (if Chromium is missing: `playwright install chromium`)")
    else:
        log("[5/5] PDF: skipped (--no-pdf)")

    # Real token spend for this lecture: the notes call plus the vision batches.
    manifest = frames_service.load_manifest(video_id) or {}
    vision_usage = manifest.get("vision_usage") or {}
    tokens = {
        "notes_input": generation_metadata.get("input_tokens", 0),
        "notes_output": generation_metadata.get("output_tokens", 0),
        "vision_calls": vision_usage.get("calls", 0),
        "vision_input": vision_usage.get("input_tokens", 0),
        "vision_output": vision_usage.get("output_tokens", 0),
    }

    audit = study_pack.get("timestamp_audit") or {}
    diagrams = []
    # Copy the embedded frames next to the notes so the output folder is
    # self-contained: whoever checks the result sees the exact images.
    frames_out = out_dir / f"{video_id}_frames"
    for placement in study_pack.get("frames") or []:
        local = frames_service.resolve_frame_path(placement.get("image", ""))
        copied: Optional[Path] = None
        if local is not None:
            frames_out.mkdir(parents=True, exist_ok=True)
            copied = frames_out / local.name
            if not copied.exists():
                copied.write_bytes(local.read_bytes())
        diagrams.append({
            "time": placement.get("time"),
            "topic": placement.get("topic"),
            "url": placement.get("image"),
            "path": str(copied) if copied else None,
            "cached_path": str(local) if local else None,
            "text": placement.get("text", ""),
        })

    return {
        "video_id": video_id,
        "title": study_pack.get("title"),
        "duration": duration,
        "degraded": degraded,
        "degraded_reason": generation_metadata.get("degraded_reason"),
        "model": generation_metadata.get("model_name_used"),
        "notes_mode": notes_mode,
        "prompt_version": generation_metadata.get("prompt_version"),
        "grounding_audit": grounding,
        "grounding_ok": bool(grounding.get("ok", True)) if grounding else True,
        "notes_path": str(markdown_path),
        "json_path": str(json_path),
        "pdf_path": str(pdf_path) if pdf_path else None,
        "frames_enabled": bool(use_frames is not False and frames_service.frames_enabled()),
        "timestamp_audit": audit,
        "timestamps": [
            {"time": item.get("time"), "label": item.get("label")}
            for item in study_pack.get("timestamps") or []
        ],
        "diagrams": diagrams,
        "frames_dir": str(OUTPUT_DIR / "frames" / video_id),
        "tokens": tokens,
        "video_visuals": (video_notes_result or {}).get("visuals") or [],
        "video_fallback": video_fallback,
        "elapsed_seconds": round(time.time() - started, 1),
    }


def _print_summary(summary: Dict[str, Any], log=print) -> None:
    log("")
    log("=" * 68)
    log(f"Lecture   : {summary['title']} ({summary['video_id']})")
    log(f"Model     : {summary['model'] or 'none'}" + ("   [DEGRADED - no AI notes]" if summary["degraded"] else ""))
    log(f"Notes mode: {summary.get('notes_mode', 'written')}")
    if summary["degraded"]:
        log(f"Reason    : {summary['degraded_reason']}")
    log(f"Notes     : {summary['notes_path']}")
    log(f"Study pack: {summary['json_path']}")
    log(f"PDF       : {summary['pdf_path'] or '(not produced)'}")
    log(f"Took      : {summary['elapsed_seconds']}s")
    tokens = summary.get("tokens") or {}
    if any(tokens.values()):
        log(
            "Tokens    : notes "
            f"{tokens.get('notes_input', 0)} in / {tokens.get('notes_output', 0)} out"
            f"  |  vision {tokens.get('vision_calls', 0)} call(s), "
            f"{tokens.get('vision_input', 0)} in / {tokens.get('vision_output', 0)} out"
        )

    audit = summary.get("timestamp_audit") or {}
    if audit:
        log("")
        if audit.get("topics_grounded") is None:
            log(
                "Timestamps: not checked ("
                + str(audit.get("note") or "no captions")
                + "); "
                f"{audit.get('points_with_cue')}/{audit.get('points_total')} points carry a cue"
            )
        else:
            log(
                "Timestamps: "
                f"{audit.get('topics_grounded')}/{audit.get('topics_total')} topics grounded, "
                f"{audit.get('points_with_cue')}/{audit.get('points_total')} bullets carry a cue"
            )
        ungrounded = audit.get("ungrounded_topics") or []
        defects = list(ungrounded)
        if audit.get("points_without_cue"):
            defects.append(f"{audit['points_without_cue']} bullet(s) with no cue")
        if audit.get("points_off_boundary"):
            defects.append(f"{audit['points_off_boundary']} cue(s) not on a caption boundary")
        log("  defects  : " + (", ".join(defects) if defects else "none"))
        if summary.get("timestamps"):
            log("  key moments:")
            for item in summary["timestamps"]:
                log(f"    {item['time']}  {item['label']}")

    grounding = summary.get("grounding_audit") or {}
    if grounding:
        log("")
        log(
            "Grounding : "
            f"{grounding.get('points_grounded')}/{grounding.get('points_total')} points "
            f"supported by the transcript near their cue"
        )
        defects = grounding.get("defects") or []
        if defects:
            log(f"  DEFECTS  : {len(defects)} point(s) claim something the lecture does not say")
            for defect in defects:
                log(
                    f"    {defect.get('cue') or '(no cue)':>8}  {defect.get('kind')}: "
                    f"{defect.get('detail')}"
                )
                log(f"              {defect.get('text', '')[:120]}")
        else:
            log("  defects  : none")
        warnings = grounding.get("warnings") or []
        if warnings:
            log(f"  warnings : {len(warnings)}")
            for warning in warnings[:10]:
                log(f"    {warning.get('cue') or '(no cue)':>8}  {warning.get('kind')}: {warning.get('detail')}")

    log("")
    if summary["frames_enabled"]:
        diagrams = summary.get("diagrams") or []
        log(f"Diagrams embedded: {len(diagrams)}")
        for diagram in diagrams:
            log(f"  {diagram['time']}  {diagram['topic']}")
            log(f"        file: {diagram['path'] or '(missing)'}")
            if diagram.get("text"):
                log(f"        text: {diagram['text'][:160]}")
        if not diagrams:
            log("  (frames ran, but no frame was read as a diagram)")
        log(f"  frames dir: {summary['frames_dir']}")
    else:
        log("Frames: off for this run")
    log("=" * 68)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate LectraAI study notes for one YouTube lecture, without the app."
    )
    parser.add_argument("url", nargs="?", help="YouTube URL of the lecture")
    parser.add_argument(
        "--youtube",
        dest="video_url",
        help="Public YouTube URL: the model watches the video itself (no download, no IP block)",
    )
    parser.add_argument("--video", help="Local video file (used with --captions, no download)")
    parser.add_argument("--captions", help="Local .srt/.vtt file, or a pasted transcript panel saved as text (required with --video)")
    parser.add_argument(
        "--out",
        default="notes_out",
        help="Directory for the notes, study pack and PDF (default: ./notes_out)",
    )
    frames_group = parser.add_mutually_exclusive_group()
    frames_group.add_argument(
        "--frames",
        dest="use_frames",
        action="store_true",
        default=None,
        help="Force the on-screen frame stage on for this run",
    )
    frames_group.add_argument(
        "--no-frames",
        dest="use_frames",
        action="store_false",
        help="Force the on-screen frame stage off for this run",
    )
    parser.add_argument(
        "--mode",
        choices=("written", "extractive"),
        default="written",
        help="written (default): short notes written from the lecture; "
        "extractive: the lecturer's own sentences, quoted",
    )
    parser.add_argument(
        "--written-quiz",
        action="store_true",
        help="Write the MCQs with the model and audit them (default: the deterministic builder)",
    )
    parser.add_argument(
        "--allow-defects",
        action="store_true",
        help="Keep going (exit 0) when the grounding audit finds a defect",
    )
    parser.add_argument("--no-pdf", action="store_true", help="Skip PDF rendering")
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON")
    args = parser.parse_args(argv)

    log = (lambda *a, **k: None) if args.json else print
    if not args.url and not args.captions and not args.video_url:
        print(
            "Pass a YouTube URL, or --captions with a local transcript "
            "(the transcript has to come from somewhere)."
        )
        return 2
    if args.video_url and args.url:
        print("Pass either --youtube or a positional URL, not both.")
        return 2
    if args.url and (args.video or args.captions):
        print("Pass either a YouTube URL or --video/--captions, not both.")
        return 2
    if args.video and not args.captions:
        print("--video also needs --captions (an .srt/.vtt file, or a pasted transcript saved as text).")
        return 2
    try:
        summary = build_notes(
            args.url,
            video_url=args.video_url,
            out_dir=Path(args.out),
            video_path=Path(args.video) if args.video else None,
            captions_path=Path(args.captions) if args.captions else None,
            use_frames=args.use_frames,
            make_pdf=not args.no_pdf,
            mode=args.mode,
            written_quiz=args.written_quiz,
            log=log,
        )
    except Exception as error:  # noqa: BLE001 - the CLI is the error surface
        print(f"\nFailed: {type(error).__name__}: {error}")
        return 1

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        _print_summary(summary)

    # A point that claims something the lecture does not say is a failure, not a
    # note in a log: the run exits non-zero unless the caller accepts it.
    if not summary.get("grounding_ok", True) and not args.allow_defects:
        print(
            "\nGrounding check FAILED: "
            f"{(summary.get('grounding_audit') or {}).get('defect_count', 0)} defect(s). "
            "Fix the notes or re-run with --allow-defects."
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
