import os
import re
import json
import logging
import http.cookiejar
import requests
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from xml.etree import ElementTree
from youtube_transcript_api import (
    YouTubeTranscriptApi,
    TranscriptsDisabled,
    NoTranscriptFound,
    VideoUnavailable
)

from config import BASE_DIR
from utils.timestamps import normalize_transcript_segments

logger = logging.getLogger("transcript_service")

_ENGLISH_LANGUAGE_CODES = ("en", "en-US", "en-GB")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _format_timestamp(seconds: float) -> str:
    """
    Formats time in seconds to a ⏱ timestamp marker.
    Uses MM:SS for sub-hour offsets and rolls over to H:MM:SS at/after one hour
    so long lectures (> 100 min) never emit ambiguous 3-digit-minute markers.
    """
    total = max(0, int(seconds))
    hrs = total // 3600
    mins = (total % 3600) // 60
    secs = total % 60
    if hrs > 0:
        return f"⏱ {hrs:d}:{mins:02d}:{secs:02d}"
    return f"⏱ {mins:02d}:{secs:02d}"


def clean_transcript(text: str) -> str:
    """
    Deduplicates consecutive sentences and cleans transcript strings while preserving [⏱ MM:SS] timestamps.
    """
    text = " ".join(text.split())
    lines = text.split(".")
    cleaned = []
    previous = ""
    for line in lines:
        line = line.strip()
        if line and line != previous:
            cleaned.append(line)
            previous = line
    return ". ".join(cleaned)


# Caption cue markers are emitted at least this often. Notes take their per-point
# timestamps by copying these markers, so a denser cadence is what lets a topic be
# pinned to within a few seconds instead of within the old 15-second window.
CUE_INTERVAL_SECONDS = 5.0


def _segments_to_timestamped_text(segments: list[dict], cue_interval: float = CUE_INTERVAL_SECONDS) -> str:
    """Builds LLM text with frequent, source-grounded caption boundaries."""
    parts = []
    last_cue = None
    for segment in segments:
        start = segment["start_seconds"]
        if last_cue is None or start - last_cue >= cue_interval:
            parts.append(f"[{_format_timestamp(start)}]")
            last_cue = start
        parts.append(segment["text"])
    return " ".join(parts)


def _is_english_script(text: str) -> bool:
    """Rejects caption payloads that are materially written in another script.

    Language labels supplied by YouTube are not sufficient on their own: some
    generated tracks are mislabeled or a caller may accidentally request Hindi
    before English.  This guard prevents non-English caption text from entering
    note generation and timestamp alignment.
    """
    letters = [char for char in str(text or "") if char.isalpha()]
    if not letters:
        return False
    latin = sum(
        ("A" <= char <= "Z")
        or ("a" <= char <= "z")
        or ("\u00c0" <= char <= "\u024f")
        for char in letters
    )
    return latin / len(letters) >= 0.85


def page_budget(duration_seconds: float) -> str:
    """
    Decides target notes length based on video duration in minutes.
    Ensures short videos (< 15 mins) yield concise 2-4 page study notes.
    """
    duration_minutes = duration_seconds / 60
    if duration_minutes < 5:
        return "1-2 pages (Concise High-Yield Summary)"
    elif duration_minutes < 15:
        return "2-4 pages (Focused Study Guide)"
    elif duration_minutes < 30:
        return "4-6 pages (Detailed Courseware)"
    elif duration_minutes < 60:
        return "6-8 pages (Comprehensive Master Guide)"
    else:
        return "8-12 pages (Exhaustive Exam Preparation)"


def extract_video_id(url: str) -> str:
    """
    Parses a YouTube URL and extracts its 11-character video ID.
    Supports standard, youtu.be, embed, mobile, music, and Shorts formats.
    """
    if not url or not url.strip():
        raise ValueError("YouTube URL cannot be empty.")

    try:
        parsed = urlparse(url.strip())
    except Exception as e:
        raise ValueError(f"Malformed URL structure: {e}") from e

    hostname = parsed.hostname
    if not hostname:
        raise ValueError("Invalid URL: No hostname found.")

    hostname = hostname.lower()

    allowed_domains = {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be"
    }

    is_valid_domain = hostname in allowed_domains or hostname.endswith(".youtube.com")
    if not is_valid_domain:
        raise ValueError(f"Unsupported domain: '{hostname}'. Only YouTube links are supported.")

    path = parsed.path
    query = parsed.query
    video_id = None

    if hostname == "youtu.be":
        path_parts = [p for p in path.split("/") if p]
        if path_parts:
            video_id = path_parts[0]
    else:
        if path == "/watch":
            params = parse_qs(query)
            if "v" in params and params["v"]:
                video_id = params["v"][0]
        elif path.startswith(("/embed/", "/v/", "/shorts/")):
            path_parts = [p for p in path.split("/") if p]
            if len(path_parts) >= 2:
                video_id = path_parts[1]

    if not video_id:
        raise ValueError("Could not extract YouTube video ID from the provided URL format.")

    video_id = video_id.split("?")[0].split("&")[0].split("#")[0]

    if len(video_id) != 11:
        raise ValueError(
            f"Extracted video ID '{video_id}' is invalid. "
            f"YouTube video IDs must be exactly 11 characters."
        )

    if not re.match(r'^[a-zA-Z0-9_-]{11}$', video_id):
        raise ValueError(
            f"Extracted video ID '{video_id}' contains invalid characters."
        )

    return video_id


def _get_cookies_path() -> Path | None:
    """Returns the absolute path to cookies.txt if it exists, otherwise None."""
    cookies_env = os.getenv("YOUTUBE_COOKIES_PATH", "cookies.txt").strip()
    cookies_path = Path(cookies_env)
    if not cookies_path.is_absolute():
        cookies_path = BASE_DIR / cookies_path
    if cookies_path.exists():
        return cookies_path
    logger.warning(f"Cookies file NOT found at path: {cookies_path}")
    return None


# ---------------------------------------------------------------------------
# Strategy 1: yt-dlp (best anti-detection, handles PoToken)
# ---------------------------------------------------------------------------

def _fetch_via_ytdlp(video_id: str) -> tuple[str, float, dict, list] | None:
    """
    Uses yt-dlp to extract subtitle URLs, then downloads subtitles directly
    using the authenticated session. This avoids video format issues and the
    429 that occurs when yt-dlp tries to download subtitles through its own pipeline.
    Returns (timestamped_text, duration_seconds, metadata, segments) on success.
    """
    try:
        import yt_dlp
    except ImportError:
        logger.info("yt-dlp not installed, skipping strategy 1.")
        return None

    cookies_path = _get_cookies_path()

    # Build authenticated session for downloading subtitle URLs
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Accept": "*/*",
        "Origin": "https://www.youtube.com",
        "Referer": f"https://www.youtube.com/watch?v={video_id}",
    })

    if cookies_path:
        cj = http.cookiejar.MozillaCookieJar(str(cookies_path))
        try:
            cj.load(ignore_discard=True, ignore_expires=True)
            session.cookies = cj
            logger.info(f"yt-dlp strategy: Loaded {len(list(cj))} cookies")
        except Exception as ce:
            logger.warning(f"yt-dlp strategy: Could not load cookies: {ce}")

    # Use yt-dlp only to extract video metadata and subtitle URLs with fast socket timeout
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": 8,
    }
    if cookies_path:
        ydl_opts["cookiefile"] = str(cookies_path)

    try:
        logger.info("yt-dlp: Extracting video info and subtitle URLs...")
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(
                f"https://www.youtube.com/watch?v={video_id}",
                download=False
            )

        if info is None:
            logger.warning("yt-dlp: extract_info returned None")
            return None

        duration = float(info.get("duration", 0) or 0)
        metadata = {
            "channel": info.get("channel") or info.get("uploader") or "",
            "source_title": info.get("title") or "",
        }
        manual_subs = info.get("subtitles", {})
        auto_subs = info.get("automatic_captions", {})

        logger.info(
            f"yt-dlp: Found manual={list(manual_subs.keys())} "
            f"auto={list(auto_subs.keys())[:10]}"
        )

        # Prefer an English transcript even when the video also has a manual
        # transcript in another language.  The generated study topics are
        # normally English, so selecting (for example) manual Hindi before
        # auto-translated English makes deterministic topic alignment fail.
        caption_candidates = [
            ("manual", "en", manual_subs),
            ("manual", "en-US", manual_subs),
            ("manual", "en-GB", manual_subs),
            ("auto", "en", auto_subs),
            ("auto", "en-US", auto_subs),
            ("auto", "en-GB", auto_subs),
        ]
        for src_label, lang, src in caption_candidates:
            if lang not in src:
                continue
            entries = src[lang]
            # Prefer json3, fall back to other formats
            for fmt in ["json3", "srv3", "srv2", "srv1"]:
                for entry in entries:
                        if entry.get("ext") != fmt:
                            continue
                        sub_url = entry.get("url")
                        if not sub_url:
                            continue
                        logger.info(
                            f"yt-dlp: Downloading {src_label} subtitle "
                            f"lang={lang} fmt={fmt}"
                        )
                        try:
                            r = session.get(sub_url, timeout=20)
                            if r.status_code == 200:
                                if fmt == "json3":
                                    segments = _parse_json3_segments(r.json(), duration)
                                else:
                                    # srv formats are XML — parse text tags
                                    segments = _parse_srv_segments(r.text, duration)
                                text = _segments_to_timestamped_text(segments)
                                if text and segments and _is_english_script(text):
                                    logger.info(
                                        f"yt-dlp: Successfully fetched subtitle "
                                        f"({len(text)} chars)"
                                    )
                                    metadata["transcript_language"] = "en"
                                    return text, duration, metadata, segments
                                if text and segments:
                                    logger.warning(
                                        "yt-dlp: Rejected non-English text from an English-labeled track."
                                    )
                            elif r.status_code == 429:
                                logger.warning(
                                    f"yt-dlp: Subtitle download rate-limited (HTTP 429). Skipping further attempts."
                                )
                                return None
                            else:
                                logger.warning(
                                    f"yt-dlp: Subtitle download returned HTTP {r.status_code}"
                                )
                        except Exception as de:
                            logger.warning(f"yt-dlp: Subtitle download error: {de}")

        logger.warning("yt-dlp: No subtitle could be downloaded for this video.")
        return None

    except Exception as e:
        logger.warning(f"yt-dlp: extract_info failed: {type(e).__name__}: {str(e)[:300]}")
        return None


def _parse_json3_subtitles(file_path: Path) -> str:
    """Parse yt-dlp json3 subtitle file into plain text."""
    try:
        with open(file_path, encoding="utf-8") as f:
            data = json.load(f)
        return _parse_json3_data(data)
    except Exception as e:
        logger.warning(f"Failed to parse json3 subtitles at {file_path}: {e}")
        return ""


def _parse_json3_data(data: dict) -> str:
    """Parse YouTube json3 subtitle data (already loaded as dict) into text with timestamp markers."""
    lines = []
    last_timestamp_sec = -120.0
    for event in data.get("events", []):
        start_ms = event.get("tStartMs", 0)
        start_sec = start_ms / 1000.0
        segs = event.get("segs", [])
        text_chunk = "".join(seg.get("utf8", "") for seg in segs if seg.get("utf8")).strip()
        if text_chunk and text_chunk != "\n":
            if start_sec - last_timestamp_sec >= 60.0:
                lines.append(f"\n[{_format_timestamp(start_sec)}]")
                last_timestamp_sec = start_sec
            lines.append(text_chunk)
    return " ".join(lines)


def _parse_srv_xml(xml_text: str) -> str:
    """Parse YouTube srv1/srv2/srv3 XML subtitle format into plain text."""
    import re as _re
    # Remove XML tags and get text content
    text = _re.sub(r'<[^>]+>', ' ', xml_text)
    # Decode common HTML entities
    text = text.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>').replace('&quot;', '"')
    # Clean up whitespace
    return " ".join(text.split())


def _parse_json3_segments(data: dict, duration: float = 0.0) -> list[dict]:
    """Preserves every usable JSON3 caption event and its provider timing."""
    raw_segments = []
    for event in data.get("events", []):
        text = "".join(
            segment.get("utf8", "")
            for segment in event.get("segs", [])
            if segment.get("utf8")
        ).strip()
        if not text or text == "\n":
            continue
        raw_segments.append({
            "start_seconds": float(event.get("tStartMs", 0) or 0) / 1000.0,
            "duration_seconds": float(event.get("dDurationMs", 0) or 0) / 1000.0,
            "text": text,
        })
    return normalize_transcript_segments(raw_segments, duration or None)


def _parse_srv_segments(xml_text: str, duration: float = 0.0) -> list[dict]:
    """Preserves timing from YouTube SRV1/SRV2/SRV3 caption XML."""
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError:
        return []

    raw_segments = []
    for node in root.iter():
        if node.tag not in ("text", "p"):
            continue
        text = "".join(node.itertext()).strip()
        if not text:
            continue
        if node.tag == "p":
            start = float(node.attrib.get("t", 0) or 0) / 1000.0
            item_duration = float(node.attrib.get("d", 0) or 0) / 1000.0
        else:
            start = float(node.attrib.get("start", 0) or 0)
            item_duration = float(node.attrib.get("dur", 0) or 0)
        raw_segments.append({
            "start_seconds": start,
            "duration_seconds": item_duration,
            "text": text,
        })
    return normalize_transcript_segments(raw_segments, duration or None)


# ---------------------------------------------------------------------------
# Strategy 2: youtube-transcript-api with cookies + proper headers
# ---------------------------------------------------------------------------

def _build_api() -> YouTubeTranscriptApi:
    """
    Builds a YouTubeTranscriptApi instance with a cookie-authenticated session
    and realistic browser headers.
    """
    cookies_path = _get_cookies_path()

    if cookies_path:
        logger.info(f"youtube-transcript-api: Using cookies from {cookies_path}")
        try:
            session = requests.Session()
            cj = http.cookiejar.MozillaCookieJar(str(cookies_path))
            cj.load(ignore_discard=True, ignore_expires=True)
            session.cookies = cj
            # Add realistic browser headers to reduce bot detection
            session.headers.update({
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "en-US,en;q=0.9",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Referer": "https://www.youtube.com/",
            })
            return YouTubeTranscriptApi(http_client=session)
        except Exception as ce:
            logger.warning(f"Failed to load cookies from {cookies_path}: {ce}")

    return YouTubeTranscriptApi()


def _fetch_via_transcript_api(video_id: str) -> tuple[str, float, list] | None:
    """
    Fetches transcript using youtube-transcript-api with cookie auth.
    Returns (timestamped_text, duration_seconds, segments) on success.
    """
    try:
        api = _build_api()
        transcript_list = api.list(video_id)
        tracks = list(transcript_list)

        # Never request Hindi as a fallback for an English Study Pack. Prefer a
        # genuine English track; otherwise ask YouTube to translate a source
        # caption track to English before any notes or timestamps are created.
        translated = False
        needs_ai_translation = False
        try:
            transcript_track = transcript_list.find_transcript(_ENGLISH_LANGUAGE_CODES)
        except NoTranscriptFound:
            transcript_track = next(
                (track for track in tracks if getattr(track, "is_translatable", False)),
                None,
            )
            if transcript_track is None:
                transcript_track = next(iter(tracks), None)
                if transcript_track is None:
                    raise ValueError("This video has no caption track available for English translation.")
                needs_ai_translation = True
            else:
                transcript_track = transcript_track.translate("en")
                translated = True

        transcript = transcript_track.fetch()
        preview_text = " ".join(str(getattr(item, "text", "")) for item in transcript[:80])
        if not _is_english_script(preview_text):
            # A mislabeled English track must not leak non-English script into
            # the Study Pack. Try an explicitly translated source track once.
            source_track = next(
                (
                    track for track in tracks
                    if getattr(track, "language_code", "") not in _ENGLISH_LANGUAGE_CODES
                    and getattr(track, "is_translatable", False)
                ),
                None,
            )
            if source_track is None:
                needs_ai_translation = True
            else:
                transcript = source_track.translate("en").fetch()
                translated = True
                preview_text = " ".join(str(getattr(item, "text", "")) for item in transcript[:80])
                if not _is_english_script(preview_text):
                    needs_ai_translation = True

        logger.info(
            "youtube-transcript-api: Selected English transcript (%s).",
            "translated" if translated else "native/generated",
        )
        raw_segments = []
        duration = 0.0
        for item in transcript:
            start_sec = getattr(item, "start", 0.0)
            item_duration = getattr(item, "duration", 0.0)
            duration = max(duration, start_sec + item_duration)
            text_str = item.text.strip()
            if text_str:
                raw_segments.append({
                    "start_seconds": start_sec,
                    "duration_seconds": item_duration,
                    "text": text_str,
                })

        if needs_ai_translation:
            from services.ai import translate_transcript_segments_to_english
            logger.info(
                "youtube-transcript-api: Translating source captions to English while preserving timestamps."
            )
            raw_segments = translate_transcript_segments_to_english(raw_segments)
            translated = True

        segments = normalize_transcript_segments(raw_segments, duration or None)
        full_text = _segments_to_timestamped_text(segments)
        if not _is_english_script(full_text):
            raise ValueError("English-only transcript validation failed after translation.")
        logger.info("youtube-transcript-api: Fetch succeeded with timestamps.")
        return full_text, float(duration), segments

    except TranscriptsDisabled as td:
        raise ValueError(f"Transcripts are disabled for this video: {td}") from td
    except NoTranscriptFound as ntf:
        raise ValueError(f"No transcripts found in preferred languages: {ntf}") from ntf
    except VideoUnavailable as vu:
        raise ValueError(f"The video is unavailable or restricted: {vu}") from vu
    except Exception as e:
        err = str(e).lower()
        # Match actual transport/rate-limit signals.  The former bare "ip"
        # check also matched the word "transcript", misreporting ordinary
        # validation/translation failures as IP blocks.
        is_ip_block = any(kw in err for kw in [
            "ipblocked",
            "requestblocked",
            "too many requests",
            "http 429",
            "status code: 429",
            "access denied",
            "winerror 10013",
        ])
        if is_ip_block:
            logger.warning(f"youtube-transcript-api: IP block detected: {e}")
            return None  # Signal to try next strategy
        raise ValueError(f"An error occurred while fetching the YouTube transcript:\n{e}") from e


def get_video_metadata(video_id: str) -> dict:
    """Fetches lightweight public YouTube metadata for legacy cached packs."""
    try:
        response = requests.get(
            "https://www.youtube.com/oembed",
            params={
                "url": f"https://www.youtube.com/watch?v={video_id}",
                "format": "json",
            },
            timeout=5,
        )
        response.raise_for_status()
        data = response.json()
        return {
            "channel": data.get("author_name") or "",
            "source_title": data.get("title") or "",
        }
    except Exception as exc:
        logger.warning(f"Could not fetch public video metadata for {video_id}: {exc}")
        return {}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

_LOCAL_TIMESTAMP = r"\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?"
_LOCAL_CUE_RE = re.compile(
    rf"({_LOCAL_TIMESTAMP})\s*-->\s*({_LOCAL_TIMESTAMP})"
)
# A line from a pasted transcript panel: "0:06 text", "1:02:03 text", or a bare stamp
# with the words on the next line.
_STAMPED_LINE_RE = re.compile(rf"^\s*({_LOCAL_TIMESTAMP})\s*(.*)$")


def _clock_to_seconds(value: str) -> float:
    parts = value.replace(",", ".").split(":")
    seconds = float(parts[-1])
    minutes = int(parts[-2]) if len(parts) >= 2 else 0
    hours = int(parts[-3]) if len(parts) >= 3 else 0
    return hours * 3600 + minutes * 60 + seconds


def _parse_stamped_lines(lines: list) -> list:
    """Reads a pasted YouTube transcript: one cue per timestamped line.

    The transcript panel copies as `0:06 text` (or `1:02:03 text`), sometimes with the
    stamp alone on its line. Each cue ends where the next one starts, so the words keep
    the times YouTube showed and nothing is invented.
    """
    entries = []
    for line in lines:
        match = _STAMPED_LINE_RE.match(line)
        if match:
            entries.append((_clock_to_seconds(match.group(1)), [match.group(2).strip()]))
        elif entries and line.strip():
            entries[-1][1].append(line.strip())
    cues = []
    for position, (start, text_lines) in enumerate(entries):
        text = " ".join(part for part in text_lines if part)
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"\{[^}]*\}", "", text)
        text = " ".join(text.split())
        if not text:
            continue
        if position + 1 < len(entries):
            end = entries[position + 1][0]
        else:
            end = start + 4.0
        cues.append({
            "start_seconds": start,
            "duration_seconds": max(0.0, end - start),
            "end_seconds": max(start, end),
            "text": text,
        })
    return cues


def parse_local_captions(path) -> tuple[str, float, list[dict]]:
    """Reads a local .srt/.vtt (or a plain transcript) into YouTube-shaped captions.

    Local files let the whole pipeline run without YouTube: this returns the same
    timestamped text, duration and segment list the caption fetcher produces, so
    notes, timestamps and frames behave exactly as they do for a fetched video.
    """
    from pathlib import Path

    raw = Path(path).read_text(encoding="utf-8", errors="replace")
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    cues: list[dict] = []
    index = 0
    while index < len(lines):
        match = _LOCAL_CUE_RE.search(lines[index])
        if not match:
            index += 1
            continue
        start = _clock_to_seconds(match.group(1))
        end = _clock_to_seconds(match.group(2))
        index += 1
        text_lines = []
        while index < len(lines) and lines[index].strip() and not _LOCAL_CUE_RE.search(lines[index]):
            text_lines.append(lines[index])
            index += 1
        text = " ".join(text_lines)
        # Strip simple caption markup: <i>, <c.colorE5E5E5>, {\an8}, speaker tags.
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"\{[^}]*\}", "", text)
        text = " ".join(text.split())
        if text:
            cues.append({
                "start_seconds": start,
                "duration_seconds": max(0.0, end - start),
                "end_seconds": max(start, end),
                "text": text,
            })

    if not cues:
        # A pasted transcript panel: timestamps on their own, no cue blocks.
        cues = _parse_stamped_lines(lines)

    if not cues:
        # No timestamps at all: keep the words, but never invent times for them.
        plain = " ".join(
            line for line in lines if line.strip() and not line.strip().upper().startswith("WEBVTT")
        )
        return clean_transcript(plain), 0.0, []

    duration = max(cue["end_seconds"] for cue in cues)
    segments = normalize_transcript_segments(cues, duration)
    return clean_transcript(_segments_to_timestamped_text(segments)), duration, segments

def get_transcript(url: str):
    """
    Fetches the cleaned transcript, target page layout budget, and video ID from a YouTube link.

    Uses a multi-strategy approach:
    1. yt-dlp (better anti-bot evasion, handles PoToken)
    2. youtube-transcript-api with cookie auth + browser headers

    Returns:
        tuple[str, str, str, float, dict, list]: timestamp-aware transcript,
        page budget, video ID, duration, source metadata, and timed segments.
    """
    video_id = extract_video_id(url)

    logger.info(f"Fetching transcript for video ID: {video_id}")

    # --- Strategy 1: yt-dlp ---
    logger.info("Trying strategy 1: yt-dlp")
    result = _fetch_via_ytdlp(video_id)
    if result:
        raw_text, duration, metadata, segments = result
        transcript_text = clean_transcript(raw_text)
        target_pages = page_budget(duration)
        logger.info(f"Strategy 1 (yt-dlp) succeeded. Duration: {duration:.0f}s")
        return transcript_text, target_pages, video_id, float(duration), metadata, segments

    # --- Strategy 2: youtube-transcript-api ---
    logger.info("Strategy 1 failed. Trying strategy 2: youtube-transcript-api")
    result = _fetch_via_transcript_api(video_id)
    if result:
        raw_text, duration, segments = result
        transcript_text = clean_transcript(raw_text)
        target_pages = page_budget(duration)
        logger.info(f"Strategy 2 (transcript-api) succeeded. Duration: {duration:.0f}s")
        return transcript_text, target_pages, video_id, float(duration), get_video_metadata(video_id), segments

    # --- All strategies failed ---
    raise ValueError(
        "YouTube is blocking transcript requests from your IP address.\n\n"
        "This happens when YouTube detects automated requests from your network. "
        "Your cookies have been applied but the IP-level block persists.\n\n"
        "To fix this:\n"
        "1. Refresh your cookies: Open YouTube in Chrome, then re-export cookies.txt\n"
        "2. Or try again after 15-30 minutes (temporary rate limit)\n"
        "3. Or use a VPN and re-export your cookies while connected to it"
    )
