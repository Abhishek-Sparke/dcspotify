from __future__ import annotations

import asyncio
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

import discord
from discord.ext import commands

from bot.cogs.music import MusicCog
from bot.config import BotConfig
from bot.health import HealthServer
from bot.services.autoplay import AutoplayService
from bot.services.extractor import MediaExtractor
from bot.services.lyrics import LyricsService


def configure_logging() -> None:
    log_dir = Path("logs")
    log_dir.mkdir(exist_ok=True)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        log_dir / "bot.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    root.addHandler(file_handler)
    root.addHandler(stream_handler)

    # Keep noisy HTTP/gateway libraries readable while capturing voice/DAVE diagnostics
    logging.getLogger("discord.http").setLevel(logging.WARNING)

    class _VoiceDaveFilter(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            if record.levelno >= logging.INFO:
                return True
            msg = record.getMessage().lower()
            if msg.startswith("for shard id") or "keeping shard id" in msg:
                return False
            return any(k in msg for k in ("dave", "mls", "transition", "secret key", "encryption", "voice websocket"))

    voice_logger = logging.getLogger("discord.voice_state")
    voice_logger.setLevel(logging.DEBUG)
    gw_logger = logging.getLogger("discord.gateway")
    gw_logger.setLevel(logging.DEBUG)
    gw_logger.addFilter(_VoiceDaveFilter())


class DcSpotifyBot(commands.Bot):
    def __init__(self, config: BotConfig) -> None:
        intents = discord.Intents.default()
        intents.voice_states = True
        super().__init__(command_prefix="!", intents=intents)

        self.config = config
        self.extractor = MediaExtractor(
            max_playlist_items=config.max_playlist_items,
            cookies_file=config.ytdlp_cookies_file,
        )
        self.lyrics_service = LyricsService(genius_api_token=config.genius_api_token)
        self.autoplay_service = AutoplayService()
        self.health_server = HealthServer(self, config.health_port)

    async def setup_hook(self) -> None:
        await self.add_cog(
            MusicCog(
                bot=self,
                config=self.config,
                extractor=self.extractor,
                lyrics_service=self.lyrics_service,
                autoplay_service=self.autoplay_service,
            )
        )

        if self.config.discord_guild_id:
            guild = discord.Object(id=self.config.discord_guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            logging.info("Synced %d slash commands to guild %s", len(synced), self.config.discord_guild_id)
        else:
            synced = await self.tree.sync()
            logging.info("Synced %d global slash commands", len(synced))

        await self.health_server.start()

    async def on_ready(self) -> None:
        logging.info("Logged in as %s (ID: %s)", self.user, self.user.id if self.user else "?")
        await self.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.listening,
                name="/play | /lyrics | /autoplay",
            )
        )

    async def close(self) -> None:
        await self.health_server.stop()
        await self.extractor.close()
        await self.lyrics_service.close()
        await super().close()


async def run_bot() -> None:
    configure_logging()
    config = BotConfig.from_env()

    if not config.discord_token or config.discord_token == "your_discord_bot_token_here":
        logging.error(
            "DISCORD_TOKEN is missing! Copy .env.example to .env and paste your Discord bot token."
        )
        raise SystemExit(2)

    logging.info("Using FFmpeg executable: %s", config.ffmpeg_executable)
    bot = DcSpotifyBot(config)
    async with bot:
        await bot.start(config.discord_token)


if __name__ == "__main__":
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        pass
