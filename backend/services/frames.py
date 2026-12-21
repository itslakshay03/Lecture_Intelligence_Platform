"""On-screen frame capture for study notes (optional, off by default).

When `FRAME_NOTES_ENABLED` is on, a lecture is enriched with the frames that
actually appeared on screen:

  1. a low-resolution copy of the video is downloaded with yt-dlp;
  2. scene-change frames are extracted with ffmpeg (plus an opening frame and a
     sparse interval fallback for lectures that rarely change scene);
  3. a vision model transcribes each frame verbatim and says whether it holds a
     diagram, table or figure;
  4. frames with a drawing are stored as the real image (cropped to the drawing
     when the box is trustworthy) and embedded in the notes with their timestamp.

Nothing here interprets the lecture: the vision prompt only transcribes text and
reports geometry. Everything is cached per video, so a re-run costs no download
and no API calls.

The whole module is inert when the flag is off: `prepare()` returns [] and the
pipeline behaves exactly as it did before this feature existed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config import (
    FRAME_NOTES_CROP,
    FRAME_NOTES_ENABLED,
    FRAME_NOTES_MAX_FRAMES,
    FRAME_NOTES_MIN_GAP_SECONDS,
    FRAME_NOTES_MIN_INTERVAL_SECONDS,
    FRAME_NOTES_MODEL,
    FRAME_NOTES_SCENE_THRESHOLD,
    FRAME_NOTES_VIDEO_HEIGHT,
    OUTPUT_DIR,
)
from prompts.vision_frames import VISION_PROMPT, VISION_PROMPT_VERSION

logger = logging.getLogger("frames")

FRAMES_DIR = OUTPUT_DIR / "frames"
FRAMES_URL_PREFIX = "/frames"
MANIFEST_NAME = "frames.json"
MANIFEST_VERSION = 1
VISION_BATCH_SIZE = 6

# Fallback models are ordered cheapest-first. The frame pass only needs OCR, so
# a lite model is the right default for a free-tier key.
VISION_MODEL_CHAIN = (
    FRAME_NOTES_MODEL,
    "gemini-flash-lite-latest",
    "gemini-3.6-flash",
)

_LECTRA_START_RE = re.compile(r"lectra-start:\s*(\d{1,2}):(\d{2})(?::(\d{2}))?", re.IGNORECASE)
_ANY_CUE_RE = re.compile(r"\[?\s*(?:⏱\ufe0f?\s*)?(?:(\d{1,2}):)?(\d{1,3}):(\d{2})\s*\]?")
_HEADING_RE = re.compile(r"(?m)(?=^##\s)")
_FRAME_URL_RE = re.compile(r"^/frames/([A-Za-z0-9_-]{11})/([A-Za-z0-9_.-]+)$")


# ---------------------------------------------------------------------------
# Configuration and small helpers
# ---------------------------------------------------------------------------

def frames_enabled() -> bool:
    return bool(FRAME_NOTES_ENABLED)


def video_frame_dir(video_id: str) -> Path:
    return FRAMES_DIR / video_id


def _settings_fingerprint() -> str:
    payload = {
        "manifest": MANIFEST_VERSION,
        "prompt": VISION_PROMPT_VERSION,
        "model": FRAME_NOTES_MODEL,
        "height": FRAME_NOTES_VIDEO_HEIGHT,
        "threshold": FRAME_NOTES_SCENE_THRESHOLD,
        "max_frames": FRAME_NOTES_MAX_FRAMES,
        "min_interval": FRAME_NOTES_MIN_INTERVAL_SECONDS,
        "min_gap": FRAME_NOTES_MIN_GAP_SECONDS,
        "crop": FRAME_NOTES_CROP,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _ffmpeg_exe() -> str:
    """Locates ffmpeg: explicit env var, PATH, then the imageio-ffmpeg binary."""
    configured = os.getenv("FRAME_NOTES_FFMPEG", "").strip()
    if configured:
        return configured
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # optional dependency, only needed for frame notes

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - depends on the host
        raise RuntimeError(
            "ffmpeg was not found. Install it with `pip install imageio-ffmpeg` "
            "(or install ffmpeg system-wide), or set FRAME_NOTES_FFMPEG to its path."
        ) from exc


def _run(cmd: Sequence[str], timeout: float = 900.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(cmd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _seconds_from_match(match: "re.Match[str]") -> float:
    """Reads MM:SS or H:MM:SS out of a timestamp match, whichever it is."""
    values = [group for group in match.groups() if group is not None]
    if len(values) == 3:
        hours, minutes, seconds = (int(value) for value in values)
        return hours * 3600 + minutes * 60 + seconds
    minutes, seconds = (int(value) for value in values)
    return minutes * 60 + seconds


def format_clock(total_seconds: float) -> str:
    total = max(0, int(total_seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


# ---------------------------------------------------------------------------
# Manifest cache: a second run of the same video costs nothing
# ---------------------------------------------------------------------------

def _manifest_path(video_id: str) -> Path:
    return video_frame_dir(video_id) / MANIFEST_NAME


def load_manifest(video_id: str, fingerprint: Optional[str] = None) -> Optional[Dict[str, Any]]:
    path = _manifest_path(video_id)
    if not path.exists():
        return None
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Ignoring unreadable frame manifest for %s: %s", video_id, exc)
        return None
    if manifest.get("manifest_version") != MANIFEST_VERSION:
        return None
    if fingerprint and manifest.get("settings_fingerprint") != fingerprint:
        return None
    return manifest


def _save_manifest(video_id: str, manifest: Dict[str, Any]) -> None:
    directory = video_frame_dir(video_id)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / MANIFEST_NAME
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    os.replace(temporary, path)


# ---------------------------------------------------------------------------
# Stage 1: download a small copy of the lecture
# ---------------------------------------------------------------------------

def _download_video(video_id: str, destination: Path) -> Path:
    import yt_dlp

    destination.mkdir(parents=True, exist_ok=True)
    options: Dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        # Video only: the frame pass never needs audio, which halves the download.
        "format": (
            f"bestvideo[height<={FRAME_NOTES_VIDEO_HEIGHT}]"
            f"/best[height<={FRAME_NOTES_VIDEO_HEIGHT}]/best"
        ),
        "outtmpl": str(destination / "source.%(ext)s"),
        "socket_timeout": 20,
    }
    try:
        from services.transcript import _get_cookies_path

        cookies = _get_cookies_path()
        if cookies:
            options["cookiefile"] = str(cookies)
    except Exception:  # cookies are optional
        pass

    with yt_dlp.YoutubeDL(options) as downloader:
        downloader.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=True)

    candidates = sorted(
        (path for path in destination.glob("source.*") if path.suffix not in {".part", ".ytdl"}),
        key=lambda path: path.stat().st_size,
        reverse=True,
    )
    if not candidates:
        raise RuntimeError(f"yt-dlp reported success but wrote no video for {video_id}.")
    return candidates[0]


# ---------------------------------------------------------------------------
# Stage 2: frame extraction (scene changes, opening frame, sparse fallback)
# ---------------------------------------------------------------------------

def _vfr_flags() -> List[str]:
    """ffmpeg 5+ renamed -vsync to -fps_mode; support both."""
    return ["-fps_mode", "vfr"]


def _extract_with_retry(cmd: List[str]) -> subprocess.CompletedProcess:
    result = _run(cmd)
    if result.returncode != 0 and "-fps_mode" in cmd:
        legacy = [flag for flag in cmd if flag != "-fps_mode"]
        legacy[legacy.index("vfr")] = "-vsync"
        return _run(legacy)
    return result


def _scene_frame_times(stderr: str) -> List[float]:
    return [float(value) for value in re.findall(r"pts_time:([0-9]+(?:\.[0-9]+)?)", stderr)]


def extract_scene_frames(video_path: Path, out_dir: Path) -> List[Tuple[Path, float]]:
    """Extracts frames at scene changes, downscaled for the vision model."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(out_dir / "scene_%04d.jpg")
    cmd = [
        _ffmpeg_exe(), "-hide_banner", "-nostats", "-y",
        "-i", str(video_path),
        "-vf", (
            f"select='gt(scene,{FRAME_NOTES_SCENE_THRESHOLD})',showinfo,"
            f"scale=960:-2"
        ),
        "-pix_fmt", "yuvj420p",
        *_vfr_flags(),
        "-q:v", "4",
        "-frames:v", str(FRAME_NOTES_MAX_FRAMES),
        pattern,
    ]
    result = _extract_with_retry(cmd)
    if result.returncode != 0:
        logger.warning("Scene detection failed (%s); falling back to interval sampling.", result.returncode)
        return []
    times = _scene_frame_times(result.stderr)
    files = sorted(out_dir.glob("scene_*.jpg"))
    return list(zip(files, times))


def _interval_for(duration: float) -> float:
    """Seconds between fallback samples, scaled to the lecture's length.

    A fixed 20s cadence is right for a 40-minute lecture and useless for a
    30-second clip, where it would yield one frame.
    """
    if duration <= 0:
        return float(FRAME_NOTES_MIN_INTERVAL_SECONDS)
    wanted = max(1, FRAME_NOTES_MAX_FRAMES // 2)
    scaled = duration / wanted
    return max(3.0, min(float(FRAME_NOTES_MIN_INTERVAL_SECONDS), scaled))


def extract_interval_frames(
    video_path: Path,
    out_dir: Path,
    wanted: int,
    interval: Optional[float] = None,
) -> List[Tuple[Path, float]]:
    """Samples one frame every N seconds for lectures that rarely change scene."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(out_dir / "tick_%04d.jpg")
    interval = max(1.0, float(interval if interval is not None else FRAME_NOTES_MIN_INTERVAL_SECONDS))
    cmd = [
        _ffmpeg_exe(), "-hide_banner", "-nostats", "-y",
        "-i", str(video_path),
        "-vf", f"fps=1/{interval:g},scale=960:-2",
        "-pix_fmt", "yuvj420p",
        "-q:v", "4",
        "-frames:v", str(max(1, wanted)),
        pattern,
    ]
    result = _run(cmd)
    if result.returncode != 0:
        logger.warning("Interval frame sampling failed (%s).", result.returncode)
        return []
    files = sorted(out_dir.glob("tick_*.jpg"))
    return [(path, index * interval) for index, path in enumerate(files)]


def extract_opening_frame(video_path: Path, out_dir: Path) -> List[Tuple[Path, float]]:
    """Always capture one early frame: a lecture that starts on a slide has no scene cut."""
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "opening_0001.jpg"
    cmd = [
        _ffmpeg_exe(), "-hide_banner", "-nostats", "-y",
        "-ss", "1",
        "-i", str(video_path),
        "-vf", "scale=960:-2",
        "-pix_fmt", "yuvj420p",
        "-q:v", "4",
        "-frames:v", "1",
        str(target),
    ]
    result = _run(cmd)
    if result.returncode != 0 or not target.exists():
        return []
    return [(target, 1.0)]


def _merge_frames(
    groups: Sequence[Sequence[Tuple[Path, float]]],
    max_frames: int,
    min_gap: float,
) -> List[Tuple[Path, float]]:
    """Keeps frames in time order, dropping ones closer than `min_gap` seconds."""
    merged: List[Tuple[Path, float]] = []
    for path, seconds in sorted(
        (item for group in groups for item in group),
        key=lambda item: item[1],
    ):
        if merged and seconds - merged[-1][1] < min_gap:
            continue
        merged.append((path, round(float(seconds), 2)))
        if len(merged) >= max_frames:
            break
    return merged


def collect_frames(
    video_path: Path,
    work_dir: Path,
    duration: float = 0.0,
) -> List[Tuple[Path, float]]:
    """Scene frames plus an opening frame plus a fallback cadence, deduplicated."""
    scene = extract_scene_frames(video_path, work_dir)
    opening = extract_opening_frame(video_path, work_dir)

    # A slide-based lecture yields scene frames; slides that differ only in text
    # (same background) often do not, and a static whiteboard yields almost
    # none. Top up with a cadence scaled to the lecture's length.
    expected = max(6, FRAME_NOTES_MAX_FRAMES // 2)
    interval_seconds = _interval_for(duration)
    extra: List[Tuple[Path, float]] = []
    if len(scene) + len(opening) < expected:
        extra = extract_interval_frames(
            video_path, work_dir, FRAME_NOTES_MAX_FRAMES, interval_seconds
        )

    min_gap = max(1.0, min(FRAME_NOTES_MIN_GAP_SECONDS, interval_seconds))
    return _merge_frames([opening, scene, extra], FRAME_NOTES_MAX_FRAMES, min_gap)


# ---------------------------------------------------------------------------
# Stage 3: vision transcription (text and geometry only)
# ---------------------------------------------------------------------------

def _vision_models() -> List[str]:
    seen: List[str] = []
    for name in VISION_MODEL_CHAIN:
        if name and name not in seen:
            seen.append(name)
    return seen


def _image_part(path: Path) -> Dict[str, Any]:
    return {"mime_type": "image/jpeg", "data": path.read_bytes()}


def transcribe_batch(paths: Sequence[Path]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Sends up to VISION_BATCH_SIZE frames in one call and parses the JSON reply."""
    import google.generativeai as genai

    from services.ai import _load_api_keys

    usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
    last_error: Optional[Exception] = None

    try:
        api_keys = _load_api_keys()
    except Exception as exc:  # no key configured: keep the frames, skip the reading
        logger.warning("Frame transcription needs a Gemini key (%s); keeping frames unread.", exc)
        return [], usage

    for model_name in _vision_models():
        for api_key in api_keys:
            try:
                genai.configure(api_key=api_key)
                model = genai.GenerativeModel(model_name)
                parts: List[Any] = [VISION_PROMPT]
                parts.extend(_image_part(path) for path in paths)
                response = model.generate_content(parts, request_options={"timeout": 120})
                usage["calls"] += 1
                metadata = getattr(response, "usage_metadata", None)
                if metadata is not None:
                    usage["input_tokens"] += int(getattr(metadata, "prompt_token_count", 0) or 0)
                    usage["output_tokens"] += int(getattr(metadata, "candidates_token_count", 0) or 0)
                parsed = _parse_vision_json(response.text)
                if parsed:
                    return parsed, usage
                last_error = ValueError("Vision response contained no usable JSON.")
            except Exception as exc:  # noqa: BLE001 - one bad batch must not kill the lecture
                last_error = exc
                logger.warning("Frame transcription failed on %s: %s", model_name, exc)
                continue

    logger.warning("Frame transcription gave up after all models/keys: %s", last_error)
    return [], usage


def _parse_vision_json(raw: str) -> List[Dict[str, Any]]:
    if not raw:
        return []
    cleaned = raw.replace("```json", "").replace("```", "").strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            return []
        try:
            payload = json.loads(match.group(0))
        except json.JSONDecodeError:
            return []

    items = payload.get("frames") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return []
    cleaned_items: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        cleaned_items.append({
            "index": int(item.get("index") or 0),
            "text": str(item.get("text") or "").strip(),
            "has_diagram": bool(item.get("has_diagram")),
            "kind": str(item.get("kind") or "none").strip().lower() or "none",
            "box": item.get("box"),
        })
    return cleaned_items


def transcribe_frames(paths: Sequence[Path]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Batches frames through the vision model; partial failures keep what worked."""
    results: List[Dict[str, Any]] = []
    usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
    for start in range(0, len(paths), VISION_BATCH_SIZE):
        batch = list(paths[start:start + VISION_BATCH_SIZE])
        parsed, batch_usage = transcribe_batch(batch)
        usage["calls"] += batch_usage["calls"]
        usage["input_tokens"] += batch_usage["input_tokens"]
        usage["output_tokens"] += batch_usage["output_tokens"]
        for offset, item in enumerate(parsed[: len(batch)]):
            entry = dict(item)
            entry["batch_index"] = start + offset
            results.append(entry)
    return results, usage


# ---------------------------------------------------------------------------
# Stage 4: cropping the drawing out of its frame
# ---------------------------------------------------------------------------

def crop_box_is_useful(box: Any) -> bool:
    """A box is used only when it is a sane fraction of the frame."""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return False
    try:
        x, y, w, h = (float(value) for value in box)
    except (TypeError, ValueError):
        return False
    if not all(0.0 <= value <= 1.0 for value in (x, y, w, h)):
        return False
    if w <= 0.0 or h <= 0.0:
        return False
    if w * h < 0.05 or w * h > 0.85:  # too small to read, or the whole slide
        return False
    return x + w <= 1.01 and y + h <= 1.01


def crop_frame(source: Path, destination: Path, box: Sequence[float]) -> Optional[Path]:
    x, y, w, h = (float(value) for value in box)
    cmd = [
        _ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(source),
        "-vf", f"crop=iw*{w:.4f}:ih*{h:.4f}:iw*{x:.4f}:ih*{y:.4f}",
        "-q:v", "4",
        str(destination),
    ]
    result = _run(cmd, timeout=120)
    if result.returncode != 0 or not destination.exists():
        logger.warning("Crop failed for %s: %s", source.name, result.stderr[-200:])
        return None
    return destination


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def prepare(video_id: str, duration: float = 0.0) -> List[Dict[str, Any]]:
    """Returns the frame records for a YouTube lecture, using the cache when possible."""
    if not frames_enabled():
        return []

    fingerprint = _settings_fingerprint()
    cached = load_manifest(video_id, fingerprint)
    if cached is not None:
        logger.info("Frame cache hit for %s (%s frames).", video_id, len(cached.get("frames") or []))
        return list(cached.get("frames") or [])

    with tempfile.TemporaryDirectory(prefix="lectra-frames-") as temp_dir:
        video_path = _download_video(video_id, Path(temp_dir))
        logger.info(
            "Downloaded %s for frame capture (%.1f MB).",
            video_id,
            video_path.stat().st_size / (1024 * 1024),
        )
        return _build_from_video(video_id, video_path, duration, fingerprint)


def prepare_local(video_id: str, video_path: Path, duration: float = 0.0) -> List[Dict[str, Any]]:
    """Same frame pass as `prepare`, but from a video file already on disk.

    Used by the headless CLI so a lecture can be tested without YouTube. The
    cache key carries a `local` marker so it never collides with a download of
    the same id.
    """
    if not frames_enabled():
        return []

    fingerprint = f"{_settings_fingerprint()}:local"
    cached = load_manifest(video_id, fingerprint)
    if cached is not None:
        logger.info("Local frame cache hit for %s (%s frames).", video_id, len(cached.get("frames") or []))
        return list(cached.get("frames") or [])

    return _build_from_video(video_id, Path(video_path), duration, fingerprint)


def _build_from_video(
    video_id: str,
    video_path: Path,
    duration: float,
    fingerprint: str,
) -> List[Dict[str, Any]]:
    """Extracts, transcribes and stores frames for a video file on disk."""
    directory = video_frame_dir(video_id)
    directory.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="lectra-extract-") as temp_dir:
        temp_path = Path(temp_dir)
        frames = collect_frames(video_path, temp_path, duration)
        if not frames:
            logger.warning("No frames could be extracted for %s.", video_id)
            _save_manifest(video_id, {
                "manifest_version": MANIFEST_VERSION,
                "settings_fingerprint": fingerprint,
                "video_id": video_id,
                "duration": duration,
                "frames": [],
                "vision_usage": {"calls": 0, "input_tokens": 0, "output_tokens": 0},
            })
            return []

        transcriptions, usage = transcribe_frames([path for path, _ in frames])
        by_batch_index = {item["batch_index"]: item for item in transcriptions}

        records: List[Dict[str, Any]] = []
        for index, (path, seconds) in enumerate(frames):
            vision = by_batch_index.get(index, {})
            record: Dict[str, Any] = {
                "index": index,
                "seconds": seconds,
                "time": format_clock(seconds),
                "file": path.name,
                "text": vision.get("text", ""),
                "has_diagram": bool(vision.get("has_diagram")),
                "kind": vision.get("kind", "none"),
                "image": None,
            }
            if record["has_diagram"]:
                stored = directory / f"frame_{index:04d}.jpg"
                shutil.copyfile(path, stored)
                record["image"] = stored.name
                box = vision.get("box")
                # The full frame is the faithful default: a crop can cut labels
                # that sit outside the drawing. Cropping is opt-in.
                if FRAME_NOTES_CROP and crop_box_is_useful(box):
                    cropped = crop_frame(path, directory / f"frame_{index:04d}_crop.jpg", box)
                    if cropped is not None:
                        record["image"] = cropped.name
                        record["cropped"] = True
            records.append(record)

    _save_manifest(video_id, {
        "manifest_version": MANIFEST_VERSION,
        "settings_fingerprint": fingerprint,
        "video_id": video_id,
        "duration": duration,
        "frames": records,
        "vision_usage": usage,
    })
    logger.info(
        "Frame capture done for %s: %s frames, %s with a diagram, %s vision call(s).",
        video_id,
        len(records),
        sum(1 for record in records if record["has_diagram"]),
        usage["calls"],
    )
    return records


# ---------------------------------------------------------------------------
# Stage 5: putting the real frames into the notes
# ---------------------------------------------------------------------------

def _block_start_seconds(block: str) -> Optional[float]:
    match = _LECTRA_START_RE.search(block)
    if match:
        return _seconds_from_match(match)
    match = _ANY_CUE_RE.search(block)
    if match:
        return _seconds_from_match(match)
    return None


def _topic_heading(block: str) -> str:
    """Topic name from a notes block, without its heading marks or emoji."""
    first_line = block.strip().split("\n")[0]
    first_line = re.sub(r"^#+\s*", "", first_line)
    return re.sub(r"^[^\w\[]*\s*", "", first_line).strip() or "Lecture"


_DIAGRAM_REPEAT_WINDOW_SECONDS = 120.0
_SLIDE_TEXT_OVERLAP = 0.85


def _text_tokens(text: str) -> set:
    return {token for token in re.findall(r"[a-z0-9]+", (text or "").casefold()) if token}


def _is_same_slide(record: Dict[str, Any], kept: Dict[str, Any]) -> bool:
    """True when two frames almost certainly show the same slide.

    The vision pass reads the same slide differently from frame to frame: it may
    list labels in a different order, or pick up stray rules and separators. An
    exact text match therefore misses real repeats, so compare the words as a set
    and require heavy overlap within a short window.
    """
    if (record.get("kind") or "none") != (kept.get("kind") or "none"):
        return False
    try:
        gap = abs(float(record.get("seconds") or 0.0) - float(kept.get("seconds") or 0.0))
    except (TypeError, ValueError):
        gap = 0.0
    if gap > _DIAGRAM_REPEAT_WINDOW_SECONDS:
        return False
    current = _text_tokens(record.get("text"))
    previous = _text_tokens(kept.get("text"))
    if not current or not previous:
        return False
    return len(current & previous) / min(len(current), len(previous)) >= _SLIDE_TEXT_OVERLAP


def _diagram_section(record: Dict[str, Any], url: str) -> str:
    lines = [f"### 🖼️ Diagram on screen at {record['time']}", ""]
    lines.append(f"![Diagram shown at {record['time']}]({url})")
    text = (record.get("text") or "").strip()
    if text:
        clipped = text if len(text) <= 600 else text[:597].rstrip() + "…"
        lines.extend(["", f"> **On-screen text at {record['time']}:** {clipped}"])
    return "\n".join(lines)


def insert_into_notes(
    notes_md: str,
    frames: Sequence[Dict[str, Any]],
    video_id: str,
) -> Tuple[str, List[Dict[str, Any]]]:
    """Adds each diagram to the notes, under the topic it appeared with."""
    diagrams: List[Dict[str, Any]] = []
    kept: List[Dict[str, Any]] = []
    for record in frames:
        if not (record.get("has_diagram") and record.get("image")):
            continue
        # The same slide is read slightly differently from frame to frame: embed it once.
        if any(_is_same_slide(record, seen) for seen in kept):
            continue
        kept.append(record)
        diagrams.append(record)
    if not notes_md or not diagrams:
        return notes_md, []

    blocks = _HEADING_RE.split(notes_md)
    if len(blocks) < 2:
        return notes_md, []

    starts: List[Optional[float]] = [_block_start_seconds(block) for block in blocks]
    placements: List[Dict[str, Any]] = []
    additions: Dict[int, List[str]] = {}

    for record in diagrams:
        seconds = float(record.get("seconds") or 0.0)
        target = 1
        for index in range(1, len(blocks)):
            start = starts[index]
            if start is not None and start <= seconds:
                target = index
        url = f"{FRAMES_URL_PREFIX}/{video_id}/{record['image']}"
        additions.setdefault(target, []).append(_diagram_section(record, url))
        placements.append({
            "time": record["time"],
            "seconds": seconds,
            "topic": _topic_heading(blocks[target]),
            "image": url,
            "kind": record.get("kind") or "none",
            "text": (record.get("text") or "")[:600],
            "cropped": bool(record.get("cropped")),
        })

    if not additions:
        return notes_md, placements

    rebuilt: List[str] = [blocks[0].rstrip("\n")]
    for index in range(1, len(blocks)):
        block = blocks[index].rstrip("\n")
        if index in additions:
            block = block + "\n\n" + "\n\n".join(additions[index])
        rebuilt.append(block)
    return "\n\n".join(part for part in rebuilt if part.strip()) + "\n", placements


# ---------------------------------------------------------------------------
# Serving helpers
# ---------------------------------------------------------------------------

def resolve_frame_path(url: str) -> Optional[Path]:
    """Maps a `/frames/<video>/<file>` URL to a file inside FRAMES_DIR."""
    match = _FRAME_URL_RE.match(str(url or "").strip())
    if not match:
        return None
    candidate = FRAMES_DIR / match.group(1) / match.group(2)
    try:
        candidate.resolve().relative_to(FRAMES_DIR.resolve())
    except ValueError:
        return None
    return candidate if candidate.exists() else None


def data_uri(url: str) -> Optional[str]:
    """Inlines a frame as a data URI so the PDF is self-contained."""
    path = resolve_frame_path(url)
    if path is None:
        return None
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def image_resolver_for_pdf(url: str) -> Optional[str]:
    return data_uri(url)
