from __future__ import annotations

import logging
import re
from html.parser import HTMLParser
from urllib.parse import quote

import aiohttp

from bot.models import LyricsResult, SyncedLine
from bot.utils import clean_track_query

logger = logging.getLogger(__name__)

_LRC_TIMESTAMP_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_LRC_META_RE = re.compile(r"^\[[a-zA-Z]+:.*\]$")


def parse_lrc(lrc_text: str) -> list[SyncedLine]:
    """Parse LRC synced lyrics into a sorted list of SyncedLine objects."""
    if not lrc_text:
        return []

    parsed: list[SyncedLine] = []
    for raw_line in lrc_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        timestamps = list(_LRC_TIMESTAMP_RE.finditer(line))
        if not timestamps:
            continue

        lyric_text = _LRC_TIMESTAMP_RE.sub("", line).strip()
        if not lyric_text:
            lyric_text = "♪"

        for match in timestamps:
            minutes = int(match.group(1))
            seconds = int(match.group(2))
            frac_str = match.group(3) or "0"
            if len(frac_str) == 1:
                frac = int(frac_str) / 10.0
            elif len(frac_str) == 2:
                frac = int(frac_str) / 100.0
            else:
                frac = int(frac_str[:3]) / 1000.0
            total_seconds = minutes * 60 + seconds + frac
            parsed.append(SyncedLine(timestamp=total_seconds, text=lyric_text))

    parsed.sort(key=lambda item: item.timestamp)
    return parsed


def format_synced_window(
    lines: list[SyncedLine],
    elapsed: float,
    before: int = 3,
    after: int = 6,
) -> str:
    """Format a sliding window of synced lyrics highlighting the current line."""
    if not lines:
        return "*(No synced lines available)*"

    if elapsed + 0.35 < lines[0].timestamp:
        preview = "\n".join(line.text for line in lines[: max(1, after)])
        return f"**▶ ♪ Intro...**\n{preview}"

    active_idx = 0
    for idx, line in enumerate(lines):
        if line.timestamp <= elapsed + 0.35:
            active_idx = idx
        else:
            break

    start = max(0, active_idx - before)
    end = min(len(lines), active_idx + after + 1)

    rendered: list[str] = []
    if start > 0:
        rendered.append("⋮")

    for idx in range(start, end):
        text = lines[idx].text
        if idx == active_idx:
            rendered.append(f"**▶ {text}**")
        elif idx < active_idx:
            rendered.append(f"*{text}*")
        else:
            rendered.append(text)

    if end < len(lines):
        rendered.append("⋮")

    return "\n".join(rendered)


class _GeniusLyricsParser(HTMLParser):
    """Lightweight HTML parser to extract Genius lyrics containers without extra deps."""

    def __init__(self) -> None:
        super().__init__()
        self._capture_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_dict = dict(attrs)
        if tag == "div" and attr_dict.get("data-lyrics-container") == "true":
            self._capture_depth = 1
        elif self._capture_depth > 0:
            if tag == "div":
                self._capture_depth += 1
            elif tag == "br":
                self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._capture_depth > 0 and tag == "div":
            self._capture_depth -= 1
            if self._capture_depth == 0:
                self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._capture_depth > 0:
            self._chunks.append(data)

    def get_lyrics(self) -> str:
        text = "".join(self._chunks)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()


class LyricsService:
    """Fetches synced & plain lyrics using free LRCLIB, lyrics.ovh, and optional Genius."""

    def __init__(self, genius_api_token: str | None = None) -> None:
        self.genius_api_token = genius_api_token
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=10),
                headers={"User-Agent": "dcspotify/1.0 (https://github.com/dcspotify)"},
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def fetch_lyrics(self, title: str, artist: str = "") -> LyricsResult | None:
        clean_title, clean_artist = clean_track_query(title, artist)
        if not clean_title:
            return None

        result = await self._fetch_from_lrclib(clean_title, clean_artist)
        if result:
            return result

        if clean_artist:
            result = await self._fetch_from_lyrics_ovh(clean_title, clean_artist)
            if result:
                return result

        if self.genius_api_token:
            result = await self._fetch_from_genius(clean_title, clean_artist)
            if result:
                return result

        return None

    async def _fetch_from_lrclib(self, title: str, artist: str) -> LyricsResult | None:
        session = await self._get_session()

        # 1. Exact lookup when both artist & title exist
        if artist:
            try:
                params = {"track_name": title, "artist_name": artist}
                async with session.get("https://lrclib.net/api/get", params=params) as resp:
                    if resp.status == 200:
                        item = await resp.json()
                        parsed = self._lrclib_item_to_result(item, title, artist)
                        if parsed:
                            return parsed
            except Exception as exc:
                logger.debug("LRCLIB exact lookup error: %s", exc)

        # 2. Search fallback
        search_queries = [f"{artist} {title}".strip()]
        if artist:
            search_queries.append(title)

        for query in search_queries:
            try:
                async with session.get("https://lrclib.net/api/search", params={"q": query}) as resp:
                    if resp.status != 200:
                        continue
                    items = await resp.json()
                    if not isinstance(items, list) or not items:
                        continue

                    # Prefer items with syncedLyrics first, then plainLyrics
                    synced_candidates = [i for i in items if isinstance(i, dict) and i.get("syncedLyrics")]
                    plain_candidates = [i for i in items if isinstance(i, dict) and i.get("plainLyrics")]
                    chosen = (synced_candidates or plain_candidates or [None])[0]
                    if chosen:
                        parsed = self._lrclib_item_to_result(chosen, title, artist)
                        if parsed:
                            return parsed
            except Exception as exc:
                logger.debug("LRCLIB search error for %r: %s", query, exc)

        return None

    def _lrclib_item_to_result(
        self,
        item: dict,
        fallback_title: str,
        fallback_artist: str,
    ) -> LyricsResult | None:
        if not isinstance(item, dict):
            return None
        synced_raw = (item.get("syncedLyrics") or "").strip()
        plain_raw = (item.get("plainLyrics") or "").strip()
        synced_lines = parse_lrc(synced_raw)

        if not plain_raw and synced_lines:
            plain_raw = "\n".join(line.text for line in synced_lines)

        if not plain_raw and not synced_lines:
            return None

        return LyricsResult(
            title=(item.get("trackName") or fallback_title).strip(),
            artist=(item.get("artistName") or fallback_artist).strip(),
            plain_lyrics=plain_raw,
            synced_lines=synced_lines,
            source="LRCLIB",
        )

    async def _fetch_from_lyrics_ovh(self, title: str, artist: str) -> LyricsResult | None:
        session = await self._get_session()
        url = f"https://api.lyrics.ovh/v1/{quote(artist)}/{quote(title)}"
        try:
            async with session.get(url) as resp:
                if resp.status != 200:
                    return None
                payload = await resp.json()
                lyrics_text = (payload.get("lyrics") or "").strip()
                if not lyrics_text:
                    return None
                return LyricsResult(
                    title=title,
                    artist=artist,
                    plain_lyrics=lyrics_text,
                    source="lyrics.ovh",
                )
        except Exception as exc:
            logger.debug("lyrics.ovh lookup error: %s", exc)
            return None

    async def _fetch_from_genius(self, title: str, artist: str) -> LyricsResult | None:
        if not self.genius_api_token:
            return None
        session = await self._get_session()
        headers = {"Authorization": f"Bearer {self.genius_api_token}"}
        query = f"{artist} {title}".strip()
        try:
            async with session.get(
                "https://api.genius.com/search",
                params={"q": query},
                headers=headers,
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
                hits = data.get("response", {}).get("hits", [])
                if not hits:
                    return None
                song = hits[0].get("result", {})
                song_url = song.get("url")
                if not song_url:
                    return None

            async with session.get(song_url) as page_resp:
                if page_resp.status != 200:
                    return None
                html = await page_resp.text()
                parser = _GeniusLyricsParser()
                parser.feed(html)
                lyrics_text = parser.get_lyrics()
                if not lyrics_text:
                    return None
                return LyricsResult(
                    title=song.get("title") or title,
                    artist=song.get("primary_artist", {}).get("name") or artist,
                    plain_lyrics=lyrics_text,
                    source="Genius",
                    url=song_url,
                )
        except Exception as exc:
            logger.debug("Genius lookup error: %s", exc)
            return None
