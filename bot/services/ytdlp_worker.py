"""Isolated short-lived subprocess worker for yt-dlp so its ~80MB RAM is freed after each lookup."""
from __future__ import annotations

import json
import sys
from typing import Any

_KEEP_KEYS = (
    "id",
    "title",
    "webpage_url",
    "url",
    "artist",
    "uploader",
    "channel",
    "thumbnail",
    "duration",
    "http_headers",
    "acodec",
    "ext",
    "protocol",
    "extractor_key",
)


def prune_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Keep only the minimal fields needed by MediaExtractor."""
    pruned: dict[str, Any] = {}
    for key in _KEEP_KEYS:
        if key in entry and entry[key] is not None:
            pruned[key] = entry[key]
    if "thumbnail" not in pruned and isinstance(entry.get("thumbnails"), list) and entry["thumbnails"]:
        last_thumb = entry["thumbnails"][-1]
        if isinstance(last_thumb, dict) and last_thumb.get("url"):
            pruned["thumbnail"] = last_thumb["url"]
    return pruned


def prune_info(info: dict[str, Any] | None) -> dict[str, Any] | None:
    if not info or not isinstance(info, dict):
        return None
    pruned = prune_entry(info)
    if "entries" in info and info["entries"] is not None:
        pruned["entries"] = [
            prune_entry(e) for e in info["entries"] if isinstance(e, dict)
        ]
    return pruned


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
        query_or_url: str = payload["query_or_url"]
        opts: dict[str, Any] = payload["opts"]

        import yt_dlp

        with yt_dlp.YoutubeDL(opts) as ydl:
            raw_info = ydl.extract_info(query_or_url, download=False)

        result = {"ok": True, "info": prune_info(raw_info)}
        sys.stdout.write(json.dumps(result))
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
