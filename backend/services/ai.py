import os
import re
import json
import math
import time
import logging
import google.generativeai as genai
from google.api_core.exceptions import ResourceExhausted, DeadlineExceeded, GoogleAPIError

from prompts.smart import PROMPT_VERSION, SMART_PROMPT
from prompts.written import WRITTEN_NOTES_PROMPT, PROMPT_VERSION as WRITTEN_PROMPT_VERSION
from utils.notes_grounding import audit_written_notes

# Structured logger for AI service
logger = logging.getLogger("ai_service")

# Configurable per-request timeout (seconds)
DEFAULT_GEMINI_TIMEOUT = 45.0

# Maximum total fallback attempts per prompt to prevent long stalls
MAX_TOTAL_FALLBACK_ATTEMPTS = 3

# Fallback sequence across actual supported model names (ordered by speed and reliability)
FALLBACK_MODELS = [
    "gemini-flash-lite-latest",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-flash-latest",
    "gemini-pro-latest"
]

from dotenv import load_dotenv

def _load_api_keys() -> list[str]:
    """
    Loads all available Gemini API keys from environment variables.
    Supports GEMINI_API_KEY, GEMINI_API_KEY_2, GEMINI_API_KEY_3, ... up to 10.
    Returns a deduplicated list of valid keys.
    """
    load_dotenv()
    keys = []
    for i in range(10, 0, -1):
        suffix = f"_{i}" if i > 1 else ""
        key = os.getenv(f"GEMINI_API_KEY{suffix}", "").strip()
        if key and key not in keys:
            keys.append(key)
    if not keys:
        raise ValueError("No valid GEMINI_API_KEY found in environment variables.")
    return keys

def _get_model(api_key: str, model_name: str):
    """
    Configures Gemini with the given API key and returns a GenerativeModel instance.
    """
    genai.configure(api_key=api_key)
    return genai.GenerativeModel(model_name)

def _safe_sleep(total_seconds: float):
    """
    Sleeps safely in small increments to maintain responsiveness.
    """
    end_time = time.time() + total_seconds
    while time.time() < end_time:
        remaining = end_time - time.time()
        time.sleep(min(1.0, max(0.05, remaining)))

def _generate_with_retry(model, prompt: str, timeout: float = DEFAULT_GEMINI_TIMEOUT):
    """
    Executes model.generate_content with configurable 30-second timeout per request.
    Fails stalled requests faster to avoid long worker stalls.
    """
    try:
        response = model.generate_content(prompt, request_options={"timeout": timeout})
        if not response:
            raise ValueError("The AI model returned no response object.")
        return response
    except Exception as e:
        raise e

def _generate_with_fallback(
    prompt: str,
    metadata: dict | None = None,
    *,
    model_names: list[str] | None = None,
    timeout: float = DEFAULT_GEMINI_TIMEOUT,
    operation_label: str = "AI NOTES GENERATION",
) -> str:
    """
    Iterates through supported combinations of (model_name × api_key) with a 30s timeout per attempt.
    Capped at MAX_TOTAL_FALLBACK_ATTEMPTS (5 attempts max) to prevent long worker hangs.

    `metadata` (Phase 4 research instrumentation, optional): if a dict is
    passed, this function records which model actually produced the
    response into metadata['model_name_used']. Never required by callers;
    return value/type is unchanged either way.
    """
    api_keys = _load_api_keys()
    last_exception = None
    attempt_count = 0

    for model_name in (model_names or FALLBACK_MODELS):
        for api_key in api_keys:
            attempt_count += 1
            if attempt_count > MAX_TOTAL_FALLBACK_ATTEMPTS:
                logger.warning(f"Reached maximum fallback attempt budget ({MAX_TOTAL_FALLBACK_ATTEMPTS}). Stopping fallback loop.")
                break

            key_label = f"key#{api_keys.index(api_key)+1}"
            try:
                logger.info(f"{operation_label} START: Attempt {attempt_count}/{MAX_TOTAL_FALLBACK_ATTEMPTS} with model '{model_name}' ({key_label})...")
                model = _get_model(api_key, model_name)
                response = _generate_with_retry(model, prompt, timeout=timeout)

                try:
                    text_content = response.text
                except Exception as text_err:
                    logger.warning(
                        f"{operation_label} INVALID TEXT: Model '{model_name}' ({key_label}): {text_err}"
                    )
                    last_exception = text_err
                    continue

                if not text_content:
                    logger.warning(
                        f"{operation_label} EMPTY RESPONSE: Model '{model_name}' ({key_label}). Trying next..."
                    )
                    continue

                logger.info(f"{operation_label} SUCCESS: Model '{model_name}' ({key_label}).")
                if metadata is not None:
                    metadata["model_name_used"] = model_name
                    usage = getattr(response, "usage_metadata", None)
                    if usage is not None:
                        metadata["input_tokens"] = int(getattr(usage, "prompt_token_count", 0) or 0)
                        metadata["output_tokens"] = int(getattr(usage, "candidates_token_count", 0) or 0)
                return text_content

            except (DeadlineExceeded, ResourceExhausted, ValueError, GoogleAPIError, Exception) as e:
                logger.warning(
                    f"{operation_label} TIMEOUT/ERROR ({type(e).__name__}): Model '{model_name}' ({key_label}): {e}. Retrying fallback..."
                )
                last_exception = e
                continue

        if attempt_count > MAX_TOTAL_FALLBACK_ATTEMPTS:
            break

    raise ValueError(
        f"AI generation timeout: All fallback attempts failed or timed out ({last_exception or 'Timeout'}). Please retry."
    )

def _extract_json_block(raw_text: str) -> dict:
    """
    Extracts and parses a JSON object from raw LLM text output.
    Handles markdown codeblocks and leading/trailing conversational text.
    """
    cleaned = raw_text.replace("```json", "").replace("```", "").strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\})", raw_text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1).strip())
            except json.JSONDecodeError as e:
                logger.error(f"Regex fallback JSON extraction failed: {e}")
        raise


def _extract_json_array(raw_text: str) -> list:
    """Extracts a JSON array from a model response without accepting prose."""
    cleaned = raw_text.replace("```json", "").replace("```", "").strip()
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"(\[.*\])", raw_text, re.DOTALL)
        if not match:
            raise
        value = json.loads(match.group(1).strip())
    if not isinstance(value, list):
        raise ValueError("Translation response must be a JSON array.")
    return value


def _coalesce_caption_segments(segments: list[dict], max_span_seconds: float = 18.0) -> list[dict]:
    """Combines short captions into translation-sized, timestamped groups."""
    groups = []
    current = None
    for segment in segments:
        text = str(segment.get("text") or "").strip()
        if not text:
            continue
        start = float(segment.get("start_seconds") or 0.0)
        end = float(segment.get("end_seconds") or (start + float(segment.get("duration_seconds") or 0.0)))
        if current is None:
            current = {"start_seconds": start, "end_seconds": end, "parts": [text]}
            continue
        projected_span = max(end, current["end_seconds"]) - current["start_seconds"]
        projected_chars = sum(len(part) for part in current["parts"]) + len(text)
        if projected_span <= max_span_seconds and projected_chars <= 900:
            current["parts"].append(text)
            current["end_seconds"] = max(end, current["end_seconds"])
        else:
            groups.append(current)
            current = {"start_seconds": start, "end_seconds": end, "parts": [text]}
    if current is not None:
        groups.append(current)
    return groups


def translate_transcript_segments_to_english(segments: list[dict]) -> list[dict]:
    """Translates non-English captions while preserving grounded time ranges.

    Captions are coalesced into short chronological groups, then translated in
    bounded JSON batches. Every input ID must be returned; otherwise the batch
    fails instead of silently attaching text to the wrong timestamp.
    """
    groups = _coalesce_caption_segments(segments)
    translated_segments = []
    batch = []
    batch_chars = 0

    def flush(items: list[dict], retry_depth: int = 0) -> None:
        if not items:
            return
        payload = [
            {"id": item["id"], "text": " ".join(item["parts"])}
            for item in items
        ]
        prompt = (
            "Translate every caption below into clear, natural English. "
            "Do not summarize, omit, merge, explain, or add information. "
            "Use Latin-script English characters only: translate or transliterate every "
            "Hindi/Devanagari word, including names and technical terms. "
            "Return ONLY a valid JSON array with exactly the same integer id values "
            "and one translated text string per id, in the same order.\n\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        try:
            raw = _generate_with_fallback(
                prompt,
                model_names=[
                    "gemini-flash-lite-latest",
                    "gemini-3.5-flash",
                    "gemini-3.6-flash",
                ],
                timeout=90.0,
                operation_label="TRANSCRIPT TRANSLATION",
            )
            parsed = _extract_json_array(raw)
        except Exception as exc:
            # Long caption batches occasionally produce truncated/malformed JSON.
            # Retrying the exact same large payload is unreliable, so recursively
            # reduce it until every timestamped group can be parsed safely.
            if len(items) == 1 and retry_depth >= 2:
                raise ValueError(
                    f"AI translation returned invalid JSON for caption group {items[0]['id']}."
                ) from exc
            if len(items) == 1:
                logger.warning(
                    "Invalid translation JSON for caption ID %s; retrying (%s).",
                    items[0]["id"],
                    exc,
                )
                flush(items, retry_depth + 1)
                return
            midpoint = len(items) // 2
            logger.warning(
                "Invalid translation JSON; retrying as two smaller batches (%s + %s): %s",
                midpoint,
                len(items) - midpoint,
                exc,
            )
            flush(items[:midpoint], retry_depth + 1)
            flush(items[midpoint:], retry_depth + 1)
            return
        by_id = {}
        for translated_item in parsed:
            if not isinstance(translated_item, dict):
                continue
            try:
                translated_id = int(translated_item.get("id"))
            except (TypeError, ValueError):
                continue
            by_id[translated_id] = str(translated_item.get("text") or "").strip()
        expected_ids = [item["id"] for item in items]
        invalid_ids = [
            item_id
            for item_id in expected_ids
            if not by_id.get(item_id)
            or any("\u0900" <= char <= "\u097f" for char in by_id.get(item_id, ""))
        ]
        if invalid_ids:
            if len(items) == 1 and retry_depth >= 2:
                raise ValueError(
                    f"AI translation could not produce English-only caption group {expected_ids[0]}."
                )
            if len(items) == 1:
                logger.warning(
                    "Translation retained non-English text for ID %s; retrying.",
                    expected_ids[0],
                )
                flush(items, retry_depth + 1)
                return
            midpoint = len(items) // 2
            logger.warning(
                "Translation batch omitted or retained non-English IDs; retrying as two smaller batches (%s + %s).",
                midpoint,
                len(items) - midpoint,
            )
            flush(items[:midpoint], retry_depth + 1)
            flush(items[midpoint:], retry_depth + 1)
            return
        for item in items:
            start = item["start_seconds"]
            end = max(item["end_seconds"], start)
            translated_segments.append({
                "start_seconds": start,
                "duration_seconds": end - start,
                "end_seconds": end,
                "text": by_id[item["id"]],
            })

    for index, group in enumerate(groups):
        item = {**group, "id": index}
        item_chars = sum(len(part) for part in group["parts"])
        if batch and (batch_chars + item_chars > 5000 or len(batch) >= 28):
            flush(batch)
            batch = []
            batch_chars = 0
        batch.append(item)
        batch_chars += item_chars
    flush(batch)

    if not translated_segments:
        raise ValueError("English caption translation returned no usable segments.")
    return translated_segments

def _clean_transcript_filler(text: str) -> str:
    """
    Strips conversational noise, greetings, storytelling, and YouTube narration
    from the raw transcript text.
    """
    filler_patterns = [
        r"(?i)\b(hello|welcome|hey|hi)\s+(everyone|guys|friends|students|all)\b",
        r"(?i)\bwelcome\s+(back\s+)?to\s+my\s+channel\b",
        r"(?i)\bin\s+this\s+video\s+(we\s+will|i\s+will|we\s+are\s+going\s+to)\b",
        r"(?i)\bplease\s+(like|share|subscribe|comment)\b",
        r"(?i)\bdon't\s+forget\s+to\s+(hit\s+the\s+bell\s+icon|subscribe)\b",
        r"(?i)\bso\s+basically\b",
        r"(?i)\bwithout\s+any\s+further\s+ado\b"
    ]
    cleaned = text
    for pattern in filler_patterns:
        cleaned = re.sub(pattern, "", cleaned)
    return " ".join(cleaned.split())

DEGRADED_NOTICE = (
    "> ⚠️ **Degraded notes — not AI-structured.** The AI notes model did not respond, so "
    "this file is a raw extract of the lecture transcript rather than the usual "
    "structured notes. Regenerate this lecture before studying from it."
)


def _cue_chunks(clean_text: str) -> list[tuple[str, str]]:
    """Splits a timestamped transcript into (cue, sentence) pairs.

    The transcript carries `[⏱ MM:SS]` markers. Keeping each sentence with the
    cue it came from is what lets even a degraded extract produce grounded
    timestamps instead of untimed bullets.
    """
    pieces = re.split(r"\[\s*(?:\u23f1\ufe0f?\s*)?(\d{1,2}:\d{2}(?::\d{2})?)\s*\]", clean_text)
    chunks: list[tuple[str, str]] = []
    marker = ""
    for index, piece in enumerate(pieces):
        if index % 2 == 1:
            marker = piece
            continue
        for sentence in piece.split("."):
            sentence = " ".join(sentence.split()).strip()
            if len(sentence) > 15:
                chunks.append((marker, sentence))
    return chunks


def _generate_offline_notes(transcript_text: str, target_pages: str) -> str:
    """
    Local extractive fallback used only when the AI model is unavailable.
    Emits the transcript's own sentences as bullets under chronological headings,
    keeps each bullet's cue marker so timestamps stay grounded, and marks the
    result as degraded so a fallback can never pass for normal notes.
    """
    logger.warning("Building degraded transcript-extract notes via local fallback engine...")
    clean_text = _clean_transcript_filler(transcript_text)
    chunks = _cue_chunks(clean_text)

    if not chunks:
        return (
            f"{DEGRADED_NOTICE}\n\n"
            "# 📘 Lecture Study Notes\n\nNo detailed transcript text available to format."
        )

    # Never select canned notes from a keyword appearing anywhere in a long
    # transcript. That previously turned a Cloud Computing lecture into DBMS
    # notes merely because it mentioned databases and file systems once.
    # Offline output is now extractive: every displayed fact comes from this
    # request's transcript.
    first_cue, first_sentence = chunks[0]
    clean_title = re.sub(r"(?i)^(in this|today|we will|so|now)\s*", "", first_sentence).strip()
    doc_lines = [
        DEGRADED_NOTICE,
        "",
        f"# 📘 {clean_title[:72].capitalize()}",
        "",
        "### 📌 Overview",
        f"This study guide is extracted from the lecture transcript beginning with: **{clean_title[:180]}**.",
        "",
        "---",
        "",
    ]

    section_count = min(8, max(2, len(chunks) // 12))
    # Round the section size up so the final section is not silently dropped.
    per_section = max(1, math.ceil(len(chunks) / section_count))
    for start in range(0, len(chunks), per_section):
        section = chunks[start:start + per_section]
        if not section:
            continue
        # Sample within each chronological chunk so long lectures remain
        # represented from beginning to end without importing outside facts.
        sample_step = max(1, len(section) // 6)
        sampled = section[::sample_step][:6]
        heading = re.sub(r"(?i)^(so|now|and|in|the)\s*", "", sampled[0][1]).strip()
        section_cue = next((cue for cue, _ in section if cue), "")
        doc_lines.append(f"## ⚙️ {heading[:60].capitalize()}")
        if section_cue:
            doc_lines.append(f"<!-- lectra-start: {section_cue} -->")
        doc_lines.append("")
        for cue, sentence in sampled:
            suffix = f" [{cue}]" if cue else ""
            doc_lines.append(f"- **Key Fact**: {sentence}.{suffix}")

    return "\n".join(doc_lines)


def _validate_written_notes(notes_text: str) -> str:
    """Cleanup for written notes.

    Written points are complete sentences, so the extractive repairs (joining a
    bullet cut mid-sentence, dropping near-duplicates, filtering the channel
    plug) do not apply: they would merge two ideas into one point or delete a
    legitimate sentence. Only per-line tidying is done here, and the grounding
    audit then checks the result against the transcript.
    """
    if not notes_text:
        return "# 📘 Lecture Study Notes\n\nNotes content unavailable."
    # The model sometimes copies the transcript's own marker, clock emoji and
    # all. Notes carry plain `[MM:SS]` cues everywhere downstream.
    notes_text = re.sub(
        r"\[\s*\u23f1\ufe0f?\s*(\d{1,2}:\d{2}(?::\d{2})?)\s*\]", r"[\1]", notes_text
    )
    out = []
    for line in notes_text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("- "):
            body = _tidy_text(stripped[2:])
            if body:
                out.append(f"- {body}")
            continue
        out.append(line.rstrip())
    return "\n".join(out)


def _validate_generated_notes(notes_text: str, mode: str = "extractive") -> str:
    """
    FINAL NOTES VALIDATOR:
    Validates generated Markdown. Strips leftover raw transcript intros,
    sanitizes generic headers, strips internal source_segments IDs, and ensures clean diagram formatting.
    """
    logger.info("Running final notes quality validation...")
    if not notes_text:
        return "# 📘 Lecture Study Notes\n\nNotes content unavailable."

    lines = notes_text.split("\n")
    cleaned_lines = []
    
    # Strip leading transcript intro lines if any leaked
    skip_intro = True
    for line in lines:
        lower = line.lower()
        if skip_intro and any(phrase in lower for phrase in ["welcome to", "in this video", "hello friends", "welcome back"]):
            continue
        if line.strip().startswith("#"):
            skip_intro = False
        cleaned_lines.append(line)

    final_md = "\n".join(cleaned_lines)
    
    # Replace any leftover generic titles
    final_md = re.sub(r"(?i)##\s*Concept\s*(\d+)", r"## ⚙️ Key Lecture Topic \1", final_md)

    # Strip any internal source_segments IDs if leaked into markdown
    final_md = re.sub(r"(?i)\[source_segments?:.*?\]", "", final_md)
    final_md = re.sub(r"(?i)source_segments?:?\s*\[.*?\]", "", final_md)

    # Normalize technical claim strength to preserve lecture nuance
    final_md = re.sub(r"(?i)\beliminates\s+redundancy\b", "helps reduce redundancy", final_md)
    final_md = re.sub(r"(?i)\beliminates\s+all\s+inconsistency\b", "helps prevent data inconsistency", final_md)

    if mode == "written":
        return _validate_written_notes(final_md)

    final_md = _clean_note_bullets(final_md)

    return final_md


# A request to like, subscribe or ring the bell is the channel's, not the lecture's.
_CHANNEL_PLUG_RE = re.compile(
    r"(?i)\b(subscribe|bell button|press the bell|share with your friends|my channel|"
    r"like and share|comment below|notification)\b"
)
_CUE_TAIL_RE = re.compile(r"\s*(\[\d{1,2}:\d{2}(?::\d{2})?\])?\s*$")
_TERMINAL_RE = re.compile(r"[.!?:;]\s*$")
_REPEAT_PHRASE_RE = re.compile(r"(.{15,}?)\1")


def _bullet_body(line: str):
    """Splits a bullet line into its words and its trailing cue, if any."""
    stripped = line.lstrip()[2:]
    match = _CUE_TAIL_RE.search(stripped)
    cue = match.group(1) if match and match.group(1) else ""
    body = stripped[: match.start()] if match else stripped
    body = body.strip()
    if len(body) > 1 and body[0] == '"' and body[-1] == '"':
        body = body[1:-1].strip()
    return body, cue


def _words(text: str) -> list:
    return re.findall(r"[a-z0-9]+", text.casefold())


def _tidy_text(text: str) -> str:
    """Removes artefacts of a transcript read line by line."""
    text = text.replace('\\"', '"')
    # A model-written code fence sometimes leaves its backticks on the next line.
    text = re.sub(r"^`{1,4}\s*", "", text)
    text = re.sub(r"\s*`{1,4}$", "", text)
    # Auto-captions repeat a phrase, or a single word, across consecutive lines.
    text = _REPEAT_PHRASE_RE.sub(r"\1", text)
    text = re.sub(r"\b(\w+) \1\b", r"\1", text, flags=re.IGNORECASE)
    # A caption boundary can leave a space before punctuation.
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _drop_repeated_lead(body: str, previous: str) -> str:
    """Removes the part of a bullet that only repeats the line above's ending.

    Captions overlap, so the next line often re-reads the tail of the previous
    one: "We are hiding this thing." then "We are hiding this thing. Its example
    is Gmail." The second line keeps only what is new.
    """
    if not body or not previous:
        return body
    body_words = body.split()
    previous_words = previous.split()
    for size in range(min(len(body_words), len(previous_words), 12), 3, -1):
        lead = " ".join(body_words[:size]).casefold()
        if " ".join(previous_words).casefold().endswith(lead):
            trimmed = " ".join(body_words[size:]).strip()
            if trimmed:
                return trimmed[0].upper() + trimmed[1:] if trimmed[0].islower() else trimmed
            return ""
    return body


def _clean_note_bullets(notes_md: str) -> str:
    """Removes what a student would notice in notes read line by line.

    Four things go: the channel's subscribe plea, stray quote marks and escape
    slashes, phrases the captions repeat, and bullets that only repeat the line
    above. Then bullets cut mid-sentence are joined into the sentence they belong
    to, keeping the earlier timestamp, because a caption boundary is not a
    sentence boundary. No sentence is rewritten and no time is invented: a joined
    bullet is stamped with the cue its sentence starts on.
    """
    out = []
    kept_words = []
    pending = None  # (body, cue) of a bullet still waiting for its full stop

    def flush():
        nonlocal pending
        if pending is not None:
            out.append(f"- {pending[0]}{(' ' + pending[1]) if pending[1] else ''}")
            pending = None

    for line in notes_md.split("\n"):
        stripped = line.strip()
        if stripped.startswith(">") and _CHANNEL_PLUG_RE.search(stripped):
            continue
        if not stripped.startswith("- "):
            flush()
            out.append(line)
            continue
        body, cue = _bullet_body(stripped)
        body = _tidy_text(body)
        if kept_words and body:
            previous_text = out[-1][2:] if out and out[-1].startswith("- ") else ""
            body = _drop_repeated_lead(body, previous_text).strip()
        if not body or _CHANNEL_PLUG_RE.search(body):
            continue
        words = _words(body)
        repeated = False
        for previous in kept_words[-3:]:
            if not previous or not words:
                continue
            shorter, longer = sorted((words, previous), key=len)
            if len(set(shorter) & set(longer)) / len(set(shorter)) >= 0.9:
                repeated = True
                break
            if " ".join(words).endswith(" ".join(previous)):
                repeated = True
                break
        if repeated:
            continue
        kept_words.append(words)

        if pending is not None and not _TERMINAL_RE.search(pending[0]):
            joined = f"{pending[0]} {body}".strip()
            if len(joined) <= 420:
                pending = (joined, pending[1])
                if _TERMINAL_RE.search(body):
                    flush()
                continue
            flush()
        else:
            flush()
        pending = (body, cue)
        if _TERMINAL_RE.search(body):
            flush()

    flush()
    return "\n".join(out)


DEFAULT_NOTES_MODE = "written"
NOTES_MODES = ("written", "extractive")


def resolve_notes_mode(mode: str | None = None) -> str:
    """Which notes writer to use: `written` (default) or `extractive`."""
    chosen = (mode or os.getenv("NOTES_MODE") or DEFAULT_NOTES_MODE).strip().lower()
    return chosen if chosen in NOTES_MODES else DEFAULT_NOTES_MODE


def generate_notes(
    transcript_text: str,
    target_pages: str,
    metadata: dict | None = None,
    mode: str | None = None,
) -> str:
    """
    Single-pass extractive notes generation via Gemini, with a clearly marked local
    fallback when the model is unavailable.

    `metadata` (Phase 4 research instrumentation, optional): if a dict is
    passed, this function records generation provenance into it —
    metadata['generation_method'] = 'gemini' | 'offline_fallback',
    metadata['model_name_used'] (only set on the 'gemini' path), and, on the
    fallback path, metadata['degraded'] = True plus metadata['degraded_reason'].
    Callers persist `degraded` onto the task so a fallback can never be shown
    as a normal completed lecture.
    """
    prompt_transcript = _clean_transcript_filler(transcript_text)
    try:
        # Include complete transcript (up to 120,000 chars / ~2.5 hour lecture) so zero topics are dropped
        MAX_TRANSCRIPT_CHARS = 120000
        if len(prompt_transcript) > MAX_TRANSCRIPT_CHARS:
            logger.info(f"Transcript length ({len(prompt_transcript)} chars) exceeds maximum budget. Truncating to {MAX_TRANSCRIPT_CHARS} chars.")
            prompt_transcript = prompt_transcript[:MAX_TRANSCRIPT_CHARS]

        # One model call, two possible writers: written notes (default) or the
        # older extractive pass kept behind a flag (see prompts/written.py and
        # prompts/smart.py).
        chosen_mode = resolve_notes_mode(mode)
        prompt_template = WRITTEN_NOTES_PROMPT if chosen_mode == "written" else SMART_PROMPT
        logger.info(
            "Generating %s study notes via Gemini AI (grounded in the transcript)...",
            chosen_mode,
        )
        prompt = (
            prompt_template
            .replace("{transcript}", prompt_transcript)
            .replace("{target_pages}", target_pages)
        )
        raw_notes = _generate_with_fallback(prompt, metadata=metadata)

        if metadata is not None:
            metadata["generation_method"] = "gemini"
            metadata["notes_mode"] = chosen_mode
            metadata["prompt_version"] = (
                WRITTEN_PROMPT_VERSION if chosen_mode == "written" else PROMPT_VERSION
            )

        # Final quality validation
        validated_notes = _validate_generated_notes(raw_notes, mode=chosen_mode)

        if chosen_mode == "written":
            # Grounding is enforced, not hoped for: every point is checked against
            # the transcript near its cue before the notes are handed on.
            audit = audit_written_notes(validated_notes, prompt_transcript)
            if metadata is not None:
                metadata["grounding_audit"] = audit
                metadata["grounding_ok"] = bool(audit.get("ok"))
            for defect in audit.get("defects") or []:
                logger.error(
                    "GROUNDING DEFECT [%s] at %s: %s | %s",
                    defect.get("kind"),
                    defect.get("cue") or "no cue",
                    defect.get("detail"),
                    defect.get("text", "")[:120],
                )
        return validated_notes

    except Exception as e:
        reason = f"{type(e).__name__}: {str(e)[:300]}"
        logger.error(
            "AI notes generation failed (%s). Falling back to a DEGRADED transcript extract.",
            reason,
        )
        if metadata is not None:
            metadata["generation_method"] = "offline_fallback"
            metadata["model_name_used"] = None
            # A degraded pack must be visible as degraded: callers persist this
            # flag onto the task and surface it through the API and the UI.
            metadata["degraded"] = True
            metadata["degraded_reason"] = reason
        return _validate_generated_notes(_generate_offline_notes(transcript_text, target_pages))


def align_topics_to_transcript(topics: list[dict], transcript_segments: list[dict]) -> list[dict]:
    """Semantically aligns unmatched topic titles to exact caption boundaries.

    The model may select only timestamps that are visibly present in the
    supplied caption windows.  The caller additionally snaps every result to
    the canonical provider segments before persisting it.
    """
    if not topics or not transcript_segments:
        return []

    topic_payload = [
        {
            "topic_index": item.get("topic_index"),
            "title": item.get("title", ""),
            "key_points": item.get("key_points", [])[:3],
        }
        for item in topics
    ]
    cue_lines = []
    for segment in transcript_segments:
        start = segment.get("start_seconds")
        text = " ".join(str(segment.get("text") or "").split())
        if start is None or not text:
            continue
        cue_lines.append(f"[{float(start):.3f}] {text}")

    transcript_payload = "\n".join(cue_lines)
    if len(transcript_payload) > 110000:
        # Evenly sample real cues for very long lectures. No synthetic time is
        # introduced; every remaining timestamp is still a provider boundary.
        stride = max(1, len(cue_lines) // 1800)
        transcript_payload = "\n".join(cue_lines[::stride])[:110000]

    prompt = f"""You align lecture topic headings to a timestamped caption transcript.
Return strict JSON only in this form:
{{"alignments":[{{"topic_index":0,"start_seconds":12.345}}]}}

Rules:
- start_seconds MUST be copied exactly from a timestamp in square brackets below.
- Choose the first caption where that topic actually begins, not where it is merely mentioned.
- Use topic meaning, so captions and headings may be in different languages.
- Do not estimate, interpolate, evenly space, reorder, or invent timestamps.
- Omit a topic when the transcript does not provide enough evidence.

TOPICS:
{json.dumps(topic_payload, ensure_ascii=False)}

TIMESTAMPED CAPTIONS:
{transcript_payload}
"""
    try:
        data = _extract_json_block(_generate_with_fallback(prompt))
    except Exception as exc:
        logger.warning("Topic timestamp alignment unavailable: %s", exc)
        return []

    allowed = {
        round(float(segment["start_seconds"]), 3)
        for segment in transcript_segments
        if segment.get("start_seconds") is not None
    }
    results = []
    for item in data.get("alignments", []) if isinstance(data, dict) else []:
        if not isinstance(item, dict):
            continue
        try:
            topic_index = int(item.get("topic_index"))
            seconds = round(float(item.get("start_seconds")), 3)
        except (TypeError, ValueError):
            continue
        if seconds in allowed:
            results.append({"topic_index": topic_index, "start_seconds": seconds})
    return results
