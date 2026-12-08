from __future__ import annotations

import pytest

from bot.models import SyncedLine
from bot.services.lyrics import LyricsService, format_synced_window, parse_lrc


def test_parse_lrc_handles_multi_timestamps_and_sorting() -> None:
    raw = """
    [ti:Sample Song]
    [00:15.50]Second line
    [00:05.00][00:30.250]Chorus line
    [00:10.00]
    """
    lines = parse_lrc(raw)
    assert [round(line.timestamp, 3) for line in lines] == [5.0, 10.0, 15.5, 30.25]
    assert lines[0].text == "Chorus line"
    assert lines[1].text == "♪"
    assert lines[2].text == "Second line"
    assert lines[3].text == "Chorus line"


def test_format_synced_window_highlights_active_line() -> None:
    lines = [
        SyncedLine(0.0, "Line 0"),
        SyncedLine(5.0, "Line 1"),
        SyncedLine(10.0, "Line 2"),
        SyncedLine(15.0, "Line 3"),
    ]
    output = format_synced_window(lines, elapsed=6.0, before=1, after=1)
    assert "*Line 0*" in output
    assert "**▶ Line 1**" in output
    assert "Line 2" in output
    assert "Line 3" not in output


@pytest.mark.asyncio
async def test_lyrics_service_lrclib_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    service = LyricsService()

    class FakeResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def json(self):
            return {
                "trackName": "Blinding Lights",
                "artistName": "The Weeknd",
                "plainLyrics": "Yeah\nI've been tryna call",
                "syncedLyrics": "[00:10.00]Yeah\n[00:13.50]I've been tryna call",
            }

    class FakeSession:
        closed = False

        def get(self, url, params=None, headers=None):
            return FakeResp()

        async def close(self):
            pass

    monkeypatch.setattr(service, "_get_session", lambda: _async_val(FakeSession()))
    result = await service.fetch_lyrics("Blinding Lights (Official Audio)", "The Weeknd")
    assert result is not None
    assert result.title == "Blinding Lights"
    assert result.artist == "The Weeknd"
    assert result.has_synced
    assert len(result.synced_lines) == 2
    assert result.source == "LRCLIB"


async def _async_val(val):
    return val
