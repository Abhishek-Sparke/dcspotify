from __future__ import annotations

import re

_NOISE_PATTERNS = [
    re.compile(r"\((?:official\s+)?(?:music\s+)?(?:video|audio|lyric(?:s)?|visualizer|mv|hd|4k|hq|live|remaster(?:ed)?(?:\s+\d{4})?)\)", re.IGNORECASE),
    re.compile(r"\[(?:official\s+)?(?:music\s+)?(?:video|audio|lyric(?:s)?|visualizer|mv|hd|4k|hq|live|remaster(?:ed)?(?:\s+\d{4})?)\]", re.IGNORECASE),
    re.compile(r"\((?:feat\.?|ft\.?)\s+[^)]+\)", re.IGNORECASE),
    re.compile(r"\[(?:feat\.?|ft\.?)\s+[^\]]+\]", re.IGNORECASE),
    re.compile(r"\b(?:official\s+music\s+video|official\s+video|official\s+audio|lyric\s+video)\b", re.IGNORECASE),
]

_TOPIC_SUFFIX = re.compile(r"\s*-\s*topic$", re.IGNORECASE)
_VEVO_SUFFIX = re.compile(r"vevo$", re.IGNORECASE)
_SPOTIFY_URL_RE = re.compile(
    r"(?:https?://open\.spotify\.com/(?:intl-[a-z-]+/)?|spotify:)(track|playlist|album)[/:]([A-Za-z0-9]+)",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"^https?://", re.IGNORECASE)


def is_url(value: str) -> bool:
    return bool(_URL_RE.match(value.strip()))


def parse_spotify_url(value: str) -> tuple[str, str] | None:
    """Return (kind, spotify_id) if value is a Spotify track/playlist/album URL or URI."""
    match = _SPOTIFY_URL_RE.search(value.strip())
    if not match:
        return None
    return match.group(1).lower(), match.group(2)


def clean_artist_name(artist: str) -> str:
    cleaned = _TOPIC_SUFFIX.sub("", artist.strip())
    if len(cleaned) > 4 and _VEVO_SUFFIX.search(cleaned):
        cleaned = _VEVO_SUFFIX.sub("", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def clean_track_query(title: str, artist: str = "") -> tuple[str, str]:
    """Strip common YouTube noise and return (clean_title, clean_artist)."""
    work_title = title.strip()
    work_artist = clean_artist_name(artist) if artist else ""

    for pattern in _NOISE_PATTERNS:
        work_title = pattern.sub("", work_title)

    work_title = re.sub(r"\s+", " ", work_title).strip(" -|")

    # Strip trailing "ft. ..." / "feat. ..." outside parentheses first
    work_title = re.sub(r"\s+(?:feat\.?|ft\.?)\s+.+$", "", work_title, flags=re.IGNORECASE).strip()

    # Handle YouTube titles like "ChannelName - Artist - Song" or "Artist - Song"
    parts = [part.strip() for part in work_title.split(" - ") if part.strip()]
    if len(parts) >= 2:
        compact_artist = re.sub(r"[^a-z0-9]+", "", work_artist.lower()) if work_artist else ""
        compact_first = re.sub(r"[^a-z0-9]+", "", parts[0].lower())
        if len(parts) >= 3 and compact_artist and (compact_artist in compact_first or compact_first in compact_artist):
            parts.pop(0)

        work_artist = parts[0]
        work_title = " - ".join(parts[1:])

    # Strip any remaining "ft. ..." after splitting
    work_title = re.sub(r"\s+(?:feat\.?|ft\.?)\s+.+$", "", work_title, flags=re.IGNORECASE).strip()
    return work_title, work_artist


def normalize_track_key(title: str, artist: str = "") -> str:
    """Normalized key for duplicate/history comparisons."""
    clean_t, clean_a = clean_track_query(title, artist)
    combined = f"{clean_a} {clean_t}".lower()
    return re.sub(r"[^a-z0-9]+", "", combined)


def format_duration(seconds: int | float | None) -> str:
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def build_progress_bar(elapsed: float, total: int | None, length: int = 16) -> str:
    if not total or total <= 0:
        return "🔴 LIVE"
    ratio = max(0.0, min(1.0, elapsed / total))
    pos = min(length - 1, int(ratio * length))
    bar = "".join("🔘" if i == pos else "▬" for i in range(length))
    return f"`{format_duration(elapsed)}` {bar} `{format_duration(total)}`"


def chunk_text_lines(text: str, max_chars: int = 1800) -> list[str]:
    """Split multiline text into embed-safe pages without breaking lines mid-way."""
    lines = text.splitlines()
    pages: list[str] = []
    current: list[str] = []
    current_len = 0

    for line in lines:
        if len(line) > max_chars:
            # Extremely long single line: hard-split safely
            if current:
                pages.append("\n".join(current))
                current = []
                current_len = 0
            for idx in range(0, len(line), max_chars):
                pages.append(line[idx : idx + max_chars])
            continue

        added = len(line) + (1 if current else 0)
        if current and current_len + added > max_chars:
            pages.append("\n".join(current))
            current = [line]
            current_len = len(line)
        else:
            current.append(line)
            current_len += added

    if current:
        pages.append("\n".join(current))

    return pages or ["(No lyrics text available)"]
