from __future__ import annotations

import json
import time

import pytest

from bot.models import Track
from bot.services.extractor import MediaExtractor, parse_spotify_embed_html
from bot.services.ytdlp_worker import prune_info


def test_parse_spotify_embed_html_track() -> None:
    payload = {
        "props": {
            "pageProps": {
                "state": {
                    "data": {
                        "entity": {
                            "name": "Levitating",
                            "artists": [{"name": "Dua Lipa"}],
                            "duration": 203000,
                            "visualIdentity": {"image": [{"url": "https://img.example/cover.jpg"}]},
                        }
                    }
                }
            }
        }
    }
    html = f'<html><script id="__NEXT_DATA__">{json.dumps(payload)}</script></html>'
    tracks = parse_spotify_embed_html(html, "track", 123, "Alice")
    assert len(tracks) == 1
    assert tracks[0].title == "Levitating"
    assert tracks[0].artist == "Dua Lipa"
    assert tracks[0].duration == 203
    assert tracks[0].thumbnail == "https://img.example/cover.jpg"
    assert tracks[0].needs_search_resolution is True
    assert tracks[0].requester_name == "Alice"


def test_parse_spotify_embed_html_playlist() -> None:
    payload = {
        "props": {
            "pageProps": {
                "state": {
                    "data": {
                        "entity": {
                            "trackList": [
                                {"title": "Song One", "subtitle": "Artist A", "duration": 180000},
                                {"title": "Song Two", "subtitle": "Artist B", "duration": 210000},
                            ]
                        }
                    }
                }
            }
        }
    }
    html = f'<html><script id="__NEXT_DATA__">{json.dumps(payload)}</script></html>'
    tracks = parse_spotify_embed_html(html, "playlist", 456, "Bob")
    assert len(tracks) == 2
    assert tracks[0].display_title == "Artist A - Song One"
    assert tracks[1].display_title == "Artist B - Song Two"


@pytest.mark.asyncio
async def test_resolve_stream_uses_cache_when_fresh() -> None:
    extractor = MediaExtractor()
    track = Track(
        title="Outside",
        artist="Calvin Harris",
        webpage_url="https://www.youtube.com/watch?v=J9NQFACZYEU",
        cached_stream_url="https://cdn.example/audio.webm",
        cached_headers={"User-Agent": "Test"},
        stream_expires_at=time.monotonic() + 300,
    )

    def _should_not_run(*args, **kwargs):
        raise AssertionError("Should not re-extract while cached URL is valid")

    extractor._extract_sync = _should_not_run  # type: ignore[method-assign]
    url, headers = await extractor.resolve_stream(track)
    assert url == "https://cdn.example/audio.webm"
    assert headers == {"User-Agent": "Test"}
    await extractor.close()


@pytest.mark.asyncio
async def test_resolve_stream_falls_back_to_soundcloud() -> None:
    extractor = MediaExtractor()
    track = Track(
        title="Outside (Lyrics) ft. Ellie Goulding",
        artist="7clouds",
        webpage_url="https://www.youtube.com/watch?v=J9NQFACZYEU",
    )
    calls: list[str] = []

    def _fake_extract(target: str, flat: bool = False, ignore_errors: bool = False):
        calls.append(target)
        if target.startswith("https://www.youtube.com") or target.startswith("ytsearch1:"):
            raise RuntimeError("HTTP Error 429")
        return {
            "entries": [
                {"url": "https://sc-cdn.example/preview.mp3", "duration": 30},
                {
                    "url": "https://sc-cdn.example/stream.mp3",
                    "http_headers": {"User-Agent": "SC"},
                    "duration": 225,
                },
            ]
        }

    extractor._extract_sync = _fake_extract  # type: ignore[method-assign]
    url, headers = await extractor.resolve_stream(track)
    assert url == "https://sc-cdn.example/stream.mp3"
    assert headers == {"User-Agent": "SC"}
    assert calls[-1].startswith("scsearch3:")
    await extractor.close()


def test_prune_info_strips_heavy_fields() -> None:
    raw = {
        "id": "abc123",
        "title": "Test Song",
        "url": "https://cdn.example/audio.webm",
        "formats": [{"format_id": "huge"}] * 20,
        "automatic_captions": {"en": [{"url": "huge"}]},
        "thumbnails": [{"url": "https://img/small.jpg"}, {"url": "https://img/large.jpg"}],
    }
    pruned = prune_info(raw)
    assert pruned is not None
    assert pruned["id"] == "abc123"
    assert pruned["thumbnail"] == "https://img/large.jpg"
    assert "formats" not in pruned
    assert "automatic_captions" not in pruned
