from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest

from bot.config import BotConfig
from bot.models import LoopMode, Track
from bot.player import GuildMusicPlayer


@pytest.mark.asyncio
async def test_player_queue_loop_and_volume() -> None:
    loop = asyncio.get_running_loop()
    bot = MagicMock()
    bot.loop = loop
    guild = MagicMock()
    guild.id = 999
    guild.name = "Test Guild"
    guild.voice_client = None

    config = BotConfig(
        discord_token="dummy",
        discord_guild_id=None,
        default_volume=80,
        auto_disconnect_seconds=300,
        max_playlist_items=50,
        health_port=0,
        genius_api_token=None,
        ytdlp_cookies_file=None,
        ffmpeg_executable="ffmpeg",
    )

    player = GuildMusicPlayer(
        bot=bot,
        guild=guild,
        config=config,
        extractor=MagicMock(),
        lyrics_service=MagicMock(),
        autoplay_service=MagicMock(),
    )

    try:
        assert player.loop_mode == LoopMode.OFF
        assert player.cycle_loop() == LoopMode.TRACK
        assert player.cycle_loop() == LoopMode.QUEUE
        assert player.cycle_loop() == LoopMode.OFF

        assert player.set_volume(200) == 150
        assert player.set_volume(0) == 1
        assert player.set_volume(75) == 75

        t1 = Track(title="Song 1", artist="Artist", webpage_url="https://example.com/1")
        player.enqueue([t1])
        assert len(player.queue) == 1
    finally:
        player._loop_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await player._loop_task
