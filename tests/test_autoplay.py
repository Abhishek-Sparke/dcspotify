from __future__ import annotations

import pytest

from bot.models import Track
from bot.services.autoplay import AutoplayService
from bot.utils import normalize_track_key


@pytest.mark.asyncio
async def test_autoplay_skips_recent_and_seed_tracks() -> None:
    service = AutoplayService()

    class FakeYTM:
        def get_watch_playlist(self, videoId: str, limit: int = 25):
            return {
                "tracks": [
                    {"videoId": "seed1", "title": "Seed Song", "artists": [{"name": "Artist"}], "length": "3:20"},
                    {"videoId": "recent1", "title": "Played Song", "artists": [{"name": "Artist"}], "length": "3:10"},
                    {"videoId": "fresh1", "title": "Fresh Similar Song", "artists": [{"name": "New Artist"}], "length": "3:45"},
                ]
            }

    service._ytmusic = FakeYTM()
    seed = Track(title="Seed Song", artist="Artist", webpage_url="https://youtube.com/watch?v=seed1", video_id="seed1")

    result = await service.get_similar_track(
        seed,
        recent_keys={normalize_track_key("Played Song", "Artist")},
        recent_ids={"seed1", "recent1"},
    )
    assert result is not None
    assert result.video_id == "fresh1"
    assert result.is_autoplay is True
    assert result.title == "Fresh Similar Song"
