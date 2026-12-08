from __future__ import annotations

import asyncio
import json
import logging
import random
import subprocess
import sys
from typing import Any

from ytmusicapi import YTMusic

from bot.models import Track
from bot.utils import clean_track_query, normalize_track_key

logger = logging.getLogger(__name__)


def _parse_duration_text(text: str | None) -> int | None:
    if not text:
        return None
    parts = text.strip().split(":")
    if not all(p.isdigit() for p in parts):
        return None
    total = 0
    for part in parts:
        total = total * 60 + int(part)
    return total


class AutoplayService:
    """Recommends similar tracks using YouTube Music Up Next radio & YouTube Mix (free, no keys)."""

    def __init__(self) -> None:
        self._ytmusic: YTMusic | None = None

    def _get_ytmusic(self) -> YTMusic:
        if self._ytmusic is None:
            self._ytmusic = YTMusic()
        return self._ytmusic

    def _find_related_ytmusic_sync(
        self,
        last_track: Track,
        recent_keys: set[str],
        recent_ids: set[str],
    ) -> Track | None:
        ytm = self._get_ytmusic()
        seed_id = last_track.video_id

        if not seed_id:
            clean_title, clean_artist = clean_track_query(last_track.title, last_track.artist)
            query = f"{clean_artist} {clean_title}".strip()
            results = ytm.search(query, filter="songs", limit=3)
            if results:
                seed_id = results[0].get("videoId")

        if not seed_id:
            return None

        watch = ytm.get_watch_playlist(videoId=seed_id, limit=25)
        raw_tracks = watch.get("tracks") or []
        candidates: list[Track] = []

        for item in raw_tracks:
            vid = item.get("videoId")
            if not vid or vid == seed_id or vid in recent_ids:
                continue

            title = (item.get("title") or "").strip()
            if not title:
                continue

            artists = item.get("artists") or []
            artist = ", ".join(a.get("name", "").strip() for a in artists if isinstance(a, dict) and a.get("name"))
            key = normalize_track_key(title, artist)
            if key in recent_keys:
                continue

            duration = _parse_duration_text(item.get("length"))
            if duration is not None and (duration < 30 or duration > 720):
                continue

            thumbs = item.get("thumbnail") or []
            thumb_url = thumbs[-1].get("url") if isinstance(thumbs, list) and thumbs else None

            candidates.append(
                Track(
                    title=title,
                    artist=artist,
                    webpage_url=f"https://www.youtube.com/watch?v={vid}",
                    duration=duration,
                    thumbnail=thumb_url,
                    video_id=vid,
                    source="autoplay",
                    requester_name="Autoplay Radio",
                    is_autoplay=True,
                )
            )

        if not candidates:
            return None

        # Pick randomly among top 3 fresh candidates for natural radio variety
        return random.choice(candidates[:3])

    def _find_related_yt_mix_sync(
        self,
        video_id: str,
        recent_keys: set[str],
        recent_ids: set[str],
    ) -> Track | None:
        mix_url = f"https://www.youtube.com/watch?v={video_id}&list=RD{video_id}"
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": "in_playlist",
            "playlistend": 15,
            "ignoreerrors": True,
        }
        payload = json.dumps({"query_or_url": mix_url, "opts": opts})
        proc = subprocess.run(
            [sys.executable, "-m", "bot.services.ytdlp_worker"],
            input=payload,
            text=True,
            capture_output=True,
            timeout=45,
        )
        if not proc.stdout.strip():
            return None
        parsed = json.loads(proc.stdout.strip())
        info = parsed.get("info") if parsed.get("ok") else None

        if not info or not info.get("entries"):
            return None

        candidates: list[Track] = []
        for entry in info["entries"]:
            if not isinstance(entry, dict):
                continue
            vid = entry.get("id")
            if not vid or vid == video_id or vid in recent_ids:
                continue
            title = (entry.get("title") or "").strip()
            if not title or title in ("[Deleted video]", "[Private video]"):
                continue
            artist = (entry.get("uploader") or entry.get("channel") or "").strip()
            if normalize_track_key(title, artist) in recent_keys:
                continue

            duration = entry.get("duration")
            if isinstance(duration, (int, float)) and (duration < 30 or duration > 720):
                continue

            candidates.append(
                Track(
                    title=title,
                    artist=artist,
                    webpage_url=f"https://www.youtube.com/watch?v={vid}",
                    duration=int(duration) if isinstance(duration, (int, float)) else None,
                    video_id=vid,
                    source="autoplay",
                    requester_name="Autoplay Radio",
                    is_autoplay=True,
                )
            )

        return random.choice(candidates[:3]) if candidates else None

    async def get_similar_track(
        self,
        last_track: Track,
        recent_keys: set[str],
        recent_ids: set[str],
    ) -> Track | None:
        try:
            track = await asyncio.to_thread(
                self._find_related_ytmusic_sync,
                last_track,
                recent_keys,
                recent_ids,
            )
            if track:
                return track
        except Exception as exc:
            logger.warning("YTMusic autoplay lookup failed: %s", exc)

        if last_track.video_id:
            try:
                return await asyncio.to_thread(
                    self._find_related_yt_mix_sync,
                    last_track.video_id,
                    recent_keys,
                    recent_ids,
                )
            except Exception as exc:
                logger.warning("YouTube Mix autoplay fallback failed: %s", exc)

        return None
