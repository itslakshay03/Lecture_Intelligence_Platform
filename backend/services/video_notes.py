"""Notes from the video itself.

Gemini ingests a public YouTube URL on Google's side, so the machine that runs
the pipeline never has to download the lecture (and never gets blocked for
trying). The model sees the frames as well as hearing the audio, which is what
lets it report what the lecturer actually drew on screen instead of guessing it
from the words.

Nothing here trusts the model with the page: it returns the notes plus a report
of the visuals it saw, and the pipeline validates every label before a figure is
drawn from it.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional

import requests

from prompts.written import WRITTEN_NOTES_PROMPT

logger = logging.getLogger("ai_service")

VIDEO_PROMPT_VERSION = "VIDEO_NOTES_v1_0"
API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_VIDEO_MODEL = "gemini-flash-latest"

# Everything before the transcript block is the writing brief, unchanged: the
# notes rules are the same whether the model hears the lecture or watches it.
_WRITING_BRIEF = WRITTEN_NOTES_PROMPT.split("=========================\nLECTURE TRANSCRIPT")[0]

VIDEO_RULES = """
<you_are_watching_the_video>
You are watching the lecture itself, not reading a transcript. You can hear the
lecturer and you can see the screen: slides, whiteboard drawings, diagrams, code.
</you_are_watching_the_video>

<video_timestamp_rules>
- The video has a timeline. Give every point the time in the video where it is said, written
  as `[MM:SS]` (or `[H:MM:SS]` past the first hour). Use the time you actually saw and heard
  it, not an estimate from where it appears in your answer.
- Never invent a time. If you cannot place a point, leave the point out.
</video_timestamp_rules>

<on_screen_report>
- Separately from the notes, report every diagram, drawing, slide or code screen the lecturer
  actually shows or draws. One entry per visual, in the order they appear.
- Put them in ONE fenced block with the info string `lectra-visual`, holding JSON:

  ```lectra-visual
  [{"time": "02:31", "kind": "diagram", "title": "three schema architecture",
    "labels": ["user", "external schema", "conceptual schema", "physical schema", "stored data"]}]
  ```

- `labels` are the words actually written on the screen, spelled as they appear, at most eight,
  in the order they are laid out (left to right, top to bottom). If the visual has no readable
  text, give an empty list.
- Never report a visual you did not see. Never fill in a label you cannot read: an incomplete
  report is fine, an invented label is a defect.
- If the lecturer shows no diagram at all, emit `[]`.
</on_screen_report>

=========================
Watch the lecture and write the notes now. In your own words, from their lecture.
"""

VIDEO_PROMPT = _WRITING_BRIEF + VIDEO_RULES

_VISUAL_BLOCK_RE = re.compile(r"```lectra-visual\s*\n(.*?)```", re.DOTALL)


def _api_keys() -> List[str]:
    keys = []
    for index in range(10, 0, -1):
        suffix = f"_{index}" if index > 1 else ""
        key = os.getenv(f"GEMINI_API_KEY{suffix}", "").strip()
        if key and key not in keys:
            keys.append(key)
    if not keys:
        raise ValueError("No valid GEMINI_API_KEY found in environment variables.")
    return keys


def _post(url: str, prompt: str, model: str, key: str, timeout: float) -> Dict[str, Any]:
    body = {
        "contents": [{"parts": [
            {"file_data": {"file_uri": url}},
            {"text": prompt},
        ]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 8192},
    }
    response = requests.post(
        f"{API_ROOT}/{model}:generateContent",
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        json=body,
        timeout=timeout,
    )
    if response.status_code != 200:
        raise RuntimeError(f"{model} HTTP {response.status_code}: {response.text[:300]}")
    payload = response.json()
    candidates = payload.get("candidates") or []
    if not candidates:
        raise RuntimeError("the model returned no candidate for the video")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(part.get("text") or "" for part in parts).strip()
    if not text:
        raise RuntimeError("the model returned no text for the video")
    return {"text": text, "usage": payload.get("usageMetadata") or {}, "model": model}


def parse_visuals(text: str) -> tuple[str, List[Dict[str, Any]]]:
    """Splits the model's answer into notes and its on-screen report."""
    visuals: List[Dict[str, Any]] = []
    match = _VISUAL_BLOCK_RE.search(text)
    if match:
        try:
            data = json.loads(match.group(1))
            if isinstance(data, list):
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    labels = [
                        str(label).strip()
                        for label in (item.get("labels") or [])
                        if str(label).strip()
                    ][:8]
                    visuals.append({
                        "time": str(item.get("time") or "").strip(),
                        "kind": str(item.get("kind") or "diagram").strip(),
                        "title": str(item.get("title") or "").strip(),
                        "labels": labels,
                    })
        except json.JSONDecodeError:
            logger.warning("The on-screen report was not valid JSON; ignoring it.")
        text = _VISUAL_BLOCK_RE.sub("", text)
    # Any other fence the model may have wrapped the notes in.
    text = re.sub(r"^```[a-z]*\s*\n", "", text.strip())
    text = re.sub(r"\n```\s*$", "", text.strip())
    return text.strip(), visuals


def generate_video_notes(
    url: str,
    *,
    model: Optional[str] = None,
    timeout: float = 100.0,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """One model call with the video itself. Raises on failure; never degrades."""
    model_name = model or os.getenv("VIDEO_NOTES_MODEL") or DEFAULT_VIDEO_MODEL
    last_error: Optional[Exception] = None
    for key in _api_keys():
        try:
            result = _post(url, VIDEO_PROMPT, model_name, key, timeout)
        except Exception as error:  # noqa: BLE001 - reported to the caller
            last_error = error
            logger.warning("Video notes attempt failed: %s", error)
            continue
        notes_md, visuals = parse_visuals(result["text"])
        usage = result["usage"]
        if metadata is not None:
            metadata.update({
                "generation_method": "gemini_video",
                "model_name_used": result["model"],
                "notes_mode": "written",
                "prompt_version": VIDEO_PROMPT_VERSION,
                "input_tokens": int(usage.get("promptTokenCount") or 0),
                "output_tokens": int(usage.get("candidatesTokenCount") or 0),
                "video_input": True,
            })
        return {"notes_md": notes_md, "visuals": visuals, "usage": usage, "model": result["model"]}
    raise RuntimeError(f"video notes failed for {url}: {last_error}")


def diagram_from_visuals(visuals: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The figure spec for the visual that actually carries a structure.

    Only a visual with at least three readable labels becomes a figure; the
    figure is drawn by the pipeline, never shipped as a screenshot.
    """
    best = None
    for visual in visuals or []:
        seen: List[str] = []
        for label in visual.get("labels") or []:
            if label and label.casefold() not in [item.casefold() for item in seen]:
                seen.append(label)
        visual = dict(visual, labels=seen)
        labels = seen
        if len(labels) < 3:
            continue
        if best is None or len(labels) > len(best["labels"]):
            best = {"labels": labels, "visual": visual}
    if not best:
        return None
    visual = best["visual"]
    return {
        "title": visual.get("title") or "Diagram from the lecture",
        "boxes": best["labels"][:8],
        "caption": f"drawn from the screen at {visual.get('time')}",
        "section": "",
        "source": "video",
        "time": visual.get("time"),
    }
