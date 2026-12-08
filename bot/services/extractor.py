from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

import aiohttp

from bot.models import Track
from bot.utils import clean_track_query, is_url, parse_spotify_url

logger = logging.getLogger(__name__)

_STREAM_CACHE_TTL_SECONDS = 4 * 3600
_QUICKJS_TAG = "v0.18.0"

_NEXT_DATA_RE = re.compile(
    r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)


def _walk_spotify_next_data(node: Any) -> dict[str, Any] | None:
    """Recursively locate the entity payload inside Spotify embed __NEXT_DATA__."""
    if isinstance(node, dict):
        if "entity" in node and isinstance(node["entity"], dict):
            return node["entity"]
        for value in node.values():
            found = _walk_spotify_next_data(value)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _walk_spotify_next_data(item)
            if found is not None:
                return found
    return None


def _parse_spotify_duration_ms(value: Any) -> int | None:
    if isinstance(value, (int, float)) and value > 0:
        return int(value // 1000)
    return None


def parse_spotify_embed_html(html: str, kind: str, requester_id: int | None, requester_name: str) -> list[Track]:
    """Parse Spotify embed HTML (__NEXT_DATA__) into Track objects without API keys."""
    match = _NEXT_DATA_RE.search(html)
    if not match:
        return []

    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError:
        return []

    entity = _walk_spotify_next_data(data)
    if not entity:
        return []

    cover_art = None
    visual_identity = entity.get("visualIdentity") or {}
    images = visual_identity.get("image") or []
    if images and isinstance(images, list) and isinstance(images[0], dict):
        cover_art = images[0].get("url")
    if not cover_art:
        cover_art = entity.get("coverArt", {}).get("sources", [{}])[0].get("url") if isinstance(entity.get("coverArt"), dict) else None

    tracks: list[Track] = []
    if kind == "track":
        title = (entity.get("name") or entity.get("title") or "").strip()
        artists = entity.get("artists") or []
        artist_names = [a.get("name", "").strip() for a in artists if isinstance(a, dict) and a.get("name")]
        artist = ", ".join(artist_names) or (entity.get("subtitle") or "").strip()
        if title:
            search_query = f"{artist} - {title}" if artist else title
            tracks.append(
                Track(
                    title=title,
                    artist=artist,
                    webpage_url=search_query,
                    duration=_parse_spotify_duration_ms(entity.get("duration")),
                    thumbnail=cover_art,
                    source="spotify",
                    requester_id=requester_id,
                    requester_name=requester_name,
                    needs_search_resolution=True,
                )
            )
        return tracks

    # Playlist or Album
    track_list = entity.get("trackList") or []
    for item in track_list:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or "").strip()
        artist = (item.get("subtitle") or "").strip()
        if not title:
            continue
        search_query = f"{artist} - {title}" if artist else title
        tracks.append(
            Track(
                title=title,
                artist=artist,
                webpage_url=search_query,
                duration=_parse_spotify_duration_ms(item.get("duration")),
                thumbnail=cover_art,
                source="spotify",
                requester_id=requester_id,
                requester_name=requester_name,
                needs_search_resolution=True,
            )
        )

    return tracks


class MediaExtractor:
    """Resolves YouTube, SoundCloud, search queries, and Spotify URLs using free tools."""

    def __init__(self, max_playlist_items: int = 50, cookies_file: str | None = None) -> None:
        self.max_playlist_items = max_playlist_items
        candidate_cookies = cookies_file or ("cookies.txt" if Path("cookies.txt").exists() else None)
        self.cookies_file = candidate_cookies if candidate_cookies and Path(candidate_cookies).exists() else None
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=15),
                headers={"User-Agent": "Mozilla/5.0 (compatible; dcspotify/1.0)"},
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    def _resolve_cookies_file(self) -> str | None:
        if self.cookies_file and Path(self.cookies_file).exists():
            return self.cookies_file
        default_cookies = Path("cookies.txt")
        if default_cookies.exists():
            return str(default_cookies)
        return None

    def _resolve_quickjs_path(self) -> str | None:
        """Locate or download the lightweight ~1.8MB QuickJS-ng binary (low RAM JS solver)."""
        system_qjs = shutil.which("qjs")
        if system_qjs:
            return system_qjs

        sys_name = platform.system().lower()
        machine = platform.machine().lower()
        if sys_name == "windows":
            asset = "qjs-windows-x86_64.exe"
            local_name = "qjs.exe"
        elif sys_name == "linux":
            if "aarch64" in machine or "arm64" in machine:
                asset = "qjs-linux-aarch64"
            else:
                asset = "qjs-linux-x86_64"
            local_name = "qjs"
        elif sys_name == "darwin":
            asset = "qjs-darwin-arm64" if "arm" in machine else "qjs-darwin-x86_64"
            local_name = "qjs"
        else:
            return None

        bin_dir = Path("bin")
        local_qjs = bin_dir / local_name
        if local_qjs.exists() and local_qjs.stat().st_size > 100_000:
            return str(local_qjs.resolve())

        url = f"https://github.com/quickjs-ng/quickjs/releases/download/{_QUICKJS_TAG}/{asset}"
        try:
            bin_dir.mkdir(exist_ok=True)
            tmp_path = bin_dir / f"{local_name}.tmp"
            logger.info("Downloading lightweight QuickJS-ng (%s) for low-RAM YouTube extraction...", asset)
            with urllib.request.urlopen(url, timeout=20) as resp:
                tmp_path.write_bytes(resp.read())
            tmp_path.replace(local_qjs)
            if sys_name != "windows":
                os.chmod(local_qjs, 0o755)
            return str(local_qjs.resolve())
        except Exception as exc:
            logger.warning("Could not download QuickJS-ng (%s): %s", url, exc)
            return None

    def _resolve_deno_path(self) -> str | None:
        try:
            import deno

            found = deno.find_deno_bin()
            if found and Path(found).exists():
                return found
        except Exception:
            pass
        return shutil.which("deno")

    def _base_ydl_opts(self, flat: bool = False, ignore_errors: bool = False) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "format": "bestaudio*/best",
            "quiet": True,
            "no_warnings": True,
            "default_search": "ytsearch",
            "nocheckcertificate": True,
            "ignoreerrors": ignore_errors,
            "extract_flat": "in_playlist" if flat else False,
            "playlistend": self.max_playlist_items,
            "noplaylist": False,
        }
        qjs_path = self._resolve_quickjs_path()
        if qjs_path:
            opts["js_runtimes"] = {"quickjs": {"path": qjs_path}}
        else:
            deno_path = self._resolve_deno_path()
            if deno_path:
                opts["js_runtimes"] = {"deno": {"path": deno_path}}
        cookiefile = self._resolve_cookies_file()
        if cookiefile:
            opts["cookiefile"] = cookiefile
        return opts

    def _extract_sync(
        self,
        query_or_url: str,
        flat: bool = False,
        ignore_errors: bool = False,
    ) -> dict[str, Any] | None:
        opts = self._base_ydl_opts(flat=flat, ignore_errors=ignore_errors)
        payload = json.dumps({"query_or_url": query_or_url, "opts": opts})
        proc = subprocess.run(
            [sys.executable, "-m", "bot.services.ytdlp_worker"],
            input=payload,
            text=True,
            capture_output=True,
            timeout=60,
        )
        raw_out = proc.stdout.strip()
        if not raw_out:
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr.strip() or f"yt-dlp worker exited with {proc.returncode}")
            return None

        data = json.loads(raw_out)
        if not data.get("ok"):
            raise RuntimeError(data.get("error") or "yt-dlp extraction failed")
        return data.get("info")

    async def resolve_spotify(
        self,
        kind: str,
        spotify_id: str,
        requester_id: int | None,
        requester_name: str,
    ) -> list[Track]:
        session = await self._get_session()
        embed_url = f"https://open.spotify.com/embed/{kind}/{spotify_id}"
        try:
            async with session.get(embed_url) as resp:
                if resp.status == 200:
                    html = await resp.text()
                    tracks = parse_spotify_embed_html(html, kind, requester_id, requester_name)
                    if tracks:
                        return tracks[: self.max_playlist_items]
        except Exception as exc:
            logger.warning("Spotify embed fetch failed for %s/%s: %s", kind, spotify_id, exc)

        # Fallback to Spotify oEmbed for single tracks/title
        oembed_url = f"https://open.spotify.com/oembed?url=https://open.spotify.com/{kind}/{spotify_id}"
        try:
            async with session.get(oembed_url) as resp:
                if resp.status == 200:
                    payload = await resp.json()
                    title = (payload.get("title") or "").strip()
                    thumb = payload.get("thumbnail_url")
                    if title:
                        return [
                            Track(
                                title=title,
                                artist="",
                                webpage_url=title,
                                thumbnail=thumb,
                                source="spotify",
                                requester_id=requester_id,
                                requester_name=requester_name,
                                needs_search_resolution=True,
                            )
                        ]
        except Exception as exc:
            logger.warning("Spotify oEmbed fetch failed for %s/%s: %s", kind, spotify_id, exc)

        return []

    def _entry_to_track(
        self,
        entry: dict[str, Any],
        requester_id: int | None,
        requester_name: str,
        source: str = "youtube",
    ) -> Track | None:
        if not entry:
            return None
        title = (entry.get("title") or "Unknown Title").strip()
        if title in ("[Deleted video]", "[Private video]"):
            return None

        video_id = entry.get("id")
        webpage_url = entry.get("webpage_url") or entry.get("url") or ""
        if video_id and (not webpage_url or not webpage_url.startswith("http")):
            webpage_url = f"https://www.youtube.com/watch?v={video_id}"

        if not webpage_url:
            return None

        artist = (entry.get("artist") or entry.get("uploader") or entry.get("channel") or "").strip()
        thumbnail = entry.get("thumbnail")
        if not thumbnail and isinstance(entry.get("thumbnails"), list) and entry["thumbnails"]:
            thumbnail = entry["thumbnails"][-1].get("url")

        duration = entry.get("duration")
        if isinstance(duration, float):
            duration = int(duration)

        # Cache direct audio stream URL if full extraction already returned one
        direct_url = entry.get("url")
        has_direct_stream = bool(
            isinstance(direct_url, str)
            and direct_url.startswith("http")
            and entry.get("acodec", "none") != "none"
        )
        # Also accept manifest/hls direct URLs returned by yt-dlp when vcodec/acodec aren't split
        if not has_direct_stream and isinstance(direct_url, str) and direct_url.startswith("http") and direct_url != webpage_url:
            has_direct_stream = bool(entry.get("ext") or entry.get("protocol"))

        return Track(
            title=title,
            artist=artist,
            webpage_url=webpage_url,
            duration=duration if isinstance(duration, int) else None,
            thumbnail=thumbnail,
            video_id=video_id,
            source=source,
            requester_id=requester_id,
            requester_name=requester_name,
            cached_stream_url=direct_url if has_direct_stream else None,
            cached_headers=dict(entry.get("http_headers") or {}) if has_direct_stream else {},
            stream_expires_at=(time.monotonic() + _STREAM_CACHE_TTL_SECONDS) if has_direct_stream else 0.0,
        )

    async def resolve_query(
        self,
        query: str,
        requester_id: int | None = None,
        requester_name: str = "Unknown",
    ) -> list[Track]:
        """Resolve a user query, YouTube/SoundCloud URL, or Spotify URL into Tracks."""
        spotify_match = parse_spotify_url(query)
        if spotify_match:
            kind, spotify_id = spotify_match
            tracks = await self.resolve_spotify(kind, spotify_id, requester_id, requester_name)
            if tracks:
                return tracks
            raise ValueError("Could not read metadata from that Spotify link (it may be private or invalid).")

        is_direct_url = is_url(query)
        info: dict[str, Any] | None = None

        if is_direct_url:
            info = await asyncio.to_thread(self._extract_sync, query.strip(), True, True)
        else:
            raw_q = query.strip()
            lower_q = raw_q.lower()
            search_targets: list[tuple[str, str]] = []
            if not any(word in lower_q for word in ("audio", "live", "remix", "cover", "acoustic", "lyrics")):
                search_targets.append((f"ytsearch1:{raw_q} audio", "youtube"))
            search_targets.append((f"ytsearch1:{raw_q}", "youtube"))
            search_targets.append((f"scsearch3:{raw_q}", "soundcloud"))

            for target, src_label in search_targets:
                try:
                    candidate = await asyncio.to_thread(self._extract_sync, target, False, False)
                    if candidate and candidate.get("entries"):
                        # Skip 30s SoundCloud previews when searching SoundCloud
                        entries = [e for e in candidate["entries"] if e]
                        if src_label == "soundcloud":
                            full_entries = [e for e in entries if (e.get("duration") or 0) > 35]
                            entries = full_entries or entries
                        if entries:
                            candidate["entries"] = [entries[0]]
                            info = candidate
                            break
                    elif candidate and candidate.get("url"):
                        info = candidate
                        break
                except Exception as exc:
                    logger.warning("%s search failed for %r: %s", src_label, query, exc)
                    continue

        if not info:
            return []

        entries = info.get("entries")
        if entries is not None:
            tracks: list[Track] = []
            for entry in entries:
                if not entry:
                    continue
                extractor_key = str(entry.get("extractor_key") or info.get("extractor_key") or "").lower()
                src = "soundcloud" if "soundcloud" in extractor_key else "youtube"
                track = self._entry_to_track(entry, requester_id, requester_name, source=src)
                if track:
                    tracks.append(track)
                if len(tracks) >= self.max_playlist_items:
                    break
            return tracks

        extractor_key = str(info.get("extractor_key") or "").lower()
        src = "soundcloud" if "soundcloud" in extractor_key else "youtube"
        single = self._entry_to_track(info, requester_id, requester_name, source=src)
        return [single] if single else []

    def _apply_extracted_info(self, track: Track, info: dict[str, Any]) -> tuple[str, dict[str, str]]:
        if "entries" in info and info["entries"]:
            entries = [e for e in info["entries"] if e]
            full_entries = [e for e in entries if (e.get("duration") or 0) > 35]
            info = (full_entries or entries)[0]

        stream_url = info.get("url")
        if not stream_url:
            raise RuntimeError(f"No playable audio stream found for {track.display_title}")

        extracted_duration = int(info["duration"]) if info.get("duration") else None
        if track.needs_search_resolution:
            track.webpage_url = info.get("webpage_url") or track.webpage_url
            track.video_id = info.get("id") or track.video_id
            track.duration = extracted_duration or track.duration
            if not track.thumbnail:
                track.thumbnail = info.get("thumbnail")
            track.needs_search_resolution = False
        else:
            track.video_id = track.video_id or info.get("id")
            if extracted_duration:
                track.duration = extracted_duration
            track.thumbnail = track.thumbnail or info.get("thumbnail")

        headers = dict(info.get("http_headers") or {})
        track.cached_stream_url = stream_url
        track.cached_headers = headers
        track.stream_expires_at = time.monotonic() + _STREAM_CACHE_TTL_SECONDS
        return stream_url, headers

    async def resolve_stream(self, track: Track) -> tuple[str, dict[str, str]]:
        """Resolve a playable audio stream URL, using cached URL or search fallbacks on YT errors."""
        if track.cached_stream_url and time.monotonic() < track.stream_expires_at:
            return track.cached_stream_url, track.cached_headers

        clean_title, clean_artist = clean_track_query(track.title, track.artist)
        fallback_query = f"{clean_artist} {clean_title}".strip() or track.display_title

        targets: list[str] = []
        if track.needs_search_resolution:
            targets.append(f"ytsearch1:{track.webpage_url} audio")
            targets.append(f"ytsearch1:{track.webpage_url}")
            targets.append(f"scsearch3:{fallback_query}")
        else:
            targets.append(track.webpage_url)
            if "soundcloud.com" not in track.webpage_url.lower():
                targets.append(f"ytsearch1:{fallback_query} audio")
                targets.append(f"scsearch3:{fallback_query}")

        last_error: Exception | None = None
        for target in targets:
            try:
                info = await asyncio.to_thread(self._extract_sync, target, False, False)
                if info:
                    return self._apply_extracted_info(track, info)
            except Exception as exc:
                last_error = exc
                logger.warning("Stream attempt failed (%s) for %s: %s", target, track.display_title, exc)

        raise RuntimeError(f"Failed to extract audio stream for {track.display_title}: {last_error}")
