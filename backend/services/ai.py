import os
import re
import json
import time
import logging
import google.generativeai as genai
from google.api_core.exceptions import ResourceExhausted, DeadlineExceeded, GoogleAPIError

from prompts.smart import SMART_PROMPT
from prompts.json_extractor import JSON_EXTRACTOR_PROMPT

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

def _generate_offline_notes(transcript_text: str, target_pages: str) -> str:
    """
    Local conceptual study guide engine fallback.
    Generates clean, technical study notes by extracting actual concepts and facts from transcript text.
    Adapts layout dynamically based on detected lecture topics (Process/Thread, DBMS/Architecture, Algorithm, Coding).
    """
    logger.info("Building clean student-friendly study notes via local conceptual engine...")
    clean_text = _clean_transcript_filler(transcript_text)
    sentences = [s.strip() for s in clean_text.replace("\n", " ").split(".") if len(s.strip()) > 15]
    
    if not sentences:
        return "# 📘 Lecture Study Notes\n\nNo detailed transcript text available to format."

    # Never select canned notes from a keyword appearing anywhere in a long
    # transcript. That previously turned a Cloud Computing lecture into DBMS
    # notes merely because it mentioned databases and file systems once.
    # Offline output is now extractive: every displayed fact comes from this
    # request's transcript.
    title_sent = sentences[0]
    clean_title = re.sub(r"(?i)^(in this|today|we will|so|now)\s*", "", title_sent).strip()
    doc_lines = [
        f"# 📘 {clean_title[:72].capitalize()}",
        "",
        "### 📌 Overview",
        f"This study guide is extracted from the lecture transcript beginning with: **{clean_title[:180]}**.",
        "",
        "---",
        "",
    ]

    section_count = min(8, max(2, len(sentences) // 12))
    chunk_size = max(1, len(sentences) // section_count)
    for section_index in range(section_count):
        chunk = sentences[section_index * chunk_size:(section_index + 1) * chunk_size]
        if not chunk:
            continue
        # Sample within each chronological chunk so long lectures remain
        # represented from beginning to end without importing outside facts.
        sample_step = max(1, len(chunk) // 6)
        sampled = chunk[::sample_step][:6]
        heading = re.sub(r"(?i)^(so|now|and|in|the)\s*", "", sampled[0]).strip()
        doc_lines.extend([f"## ⚙️ {heading[:60].capitalize()}", ""])
        doc_lines.extend(f"- **Key Fact**: {sentence}." for sentence in sampled)
        doc_lines.append("")

    return "\n".join(doc_lines)

def _validate_extracted_knowledge(data: dict) -> dict:
    """
    STAGE 4 - KNOWLEDGE VALIDATOR:
    Sanitizes extracted JSON lecture data. Ensures lecture_types classification exists,
    filters generic titles, strips conversational noise, and removes generic fallback diagrams.
    """
    logger.info("Stage 4: Validating extracted lecture knowledge...")
    if not isinstance(data, dict):
        return {"title": "Lecture Notes", "lecture_types": ["THEORY"], "topics": []}

    # Ensure lecture_types
    types = data.get("lecture_types", ["THEORY"])
    if isinstance(types, str):
        types = [types]
    data["lecture_types"] = types

    cleaned_topics = []
    seen_diagrams = set()

    for idx, topic in enumerate(data.get("topics", []), 1):
        if not isinstance(topic, dict):
            continue

        raw_title = topic.get("title", "").strip()
        # Filter generic topic titles
        if not raw_title or re.match(r"(?i)^(concept|topic|section|part)\s*\d+$", raw_title):
            raw_title = f"Lecture Topic {idx}"
        topic["title"] = raw_title

        # Validate diagram_information for compact footprint (max 6 nodes, unique diagram per lecture)
        diag = topic.get("diagram_information")
        if isinstance(diag, dict):
            m_code = diag.get("mermaid_code", "")
            node_count = len(re.findall(r"\[.*?\]", m_code))
            # Ban generic templates, duplicate diagrams, or overly large diagrams (> 6 nodes)
            if "Input Request" in m_code or "Processing Unit" in m_code or m_code in seen_diagrams or node_count > 6:
                topic["diagram_information"] = None
            else:
                seen_diagrams.add(m_code)
        else:
            topic["diagram_information"] = None

        cleaned_topics.append(topic)

    data["topics"] = cleaned_topics
    return data

def _validate_generated_notes(notes_text: str) -> str:
    """
    STAGE 7 - FINAL NOTES VALIDATOR:
    Validates generated Markdown. Strips leftover raw transcript intros,
    sanitizes generic headers, strips internal source_segments IDs, and ensures clean diagram formatting.
    """
    logger.info("Stage 7: Running final notes quality validation...")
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
    
    return final_md

def generate_notes(transcript_text: str, target_pages: str, metadata: dict | None = None) -> str:
    """
    Modular 8-Stage Adaptive Pipeline using Gemini AI with instant local conceptual fallback.
    Routes transcript through Classification, Extraction, Validation, Adaptive Generation, and Final Quality Validation.

    `metadata` (Phase 4 research instrumentation, optional): if a dict is
    passed, this function records generation provenance into it —
    metadata['generation_method'] = 'gemini' | 'offline_fallback', and
    metadata['model_name_used'] (only set on the 'gemini' path). This is
    purely additive: omitting `metadata` reproduces the exact prior
    behavior and return type (a plain notes string) unchanged.
    """
    prompt_transcript = _clean_transcript_filler(transcript_text)
    try:
        # Include complete transcript (up to 120,000 chars / ~2.5 hour lecture) so zero topics are dropped
        MAX_TRANSCRIPT_CHARS = 120000
        if len(prompt_transcript) > MAX_TRANSCRIPT_CHARS:
            logger.info(f"Transcript length ({len(prompt_transcript)} chars) exceeds maximum budget. Truncating to {MAX_TRANSCRIPT_CHARS} chars.")
            prompt_transcript = prompt_transcript[:MAX_TRANSCRIPT_CHARS]

        # Adaptive Study Notes & Visual Generation (Fast single-pass pipeline)
        logger.info("Generating adaptive study notes & decision-based visuals via Gemini AI...")
        prompt = SMART_PROMPT.replace("{lecture_json}", "{}").replace("{transcript}", prompt_transcript).replace("{target_pages}", target_pages)
        raw_notes = _generate_with_fallback(prompt, metadata=metadata)

        if metadata is not None:
            metadata["generation_method"] = "gemini"

        # STAGE 7: Final Quality Validation
        validated_notes = _validate_generated_notes(raw_notes)
        return validated_notes

    except Exception as e:
        logger.warning(f"Online AI model unavailable ({e}). Generating adaptive notes via local conceptual engine...")
        if metadata is not None:
            metadata["generation_method"] = "offline_fallback"
            metadata["model_name_used"] = None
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
