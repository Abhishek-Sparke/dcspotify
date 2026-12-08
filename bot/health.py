from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from aiohttp import web

if TYPE_CHECKING:
    from main import DcSpotifyBot

logger = logging.getLogger(__name__)


class HealthServer:
    """Lightweight HTTP healthcheck server for 24/7 container/VPS uptime monitoring."""

    def __init__(self, bot: DcSpotifyBot, port: int) -> None:
        self.bot = bot
        self.port = port
        self.started_at = time.monotonic()
        self._runner: web.AppRunner | None = None

    async def _handle_health(self, request: web.Request) -> web.Response:
        cog = self.bot.get_cog("MusicCog")
        active_players = len(getattr(cog, "players", {})) if cog else 0
        payload = {
            "status": "ok" if self.bot.is_ready() else "starting",
            "uptime_seconds": int(time.monotonic() - self.started_at),
            "guilds": len(self.bot.guilds),
            "active_players": active_players,
            "latency_ms": round(self.bot.latency * 1000, 1) if self.bot.latency else None,
        }
        return web.json_response(payload)

    async def start(self) -> None:
        if self.port <= 0:
            return
        app = web.Application()
        app.router.add_get("/", self._handle_health)
        app.router.add_get("/health", self._handle_health)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "0.0.0.0", self.port)
        await site.start()
        logger.info("Healthcheck HTTP server listening on 0.0.0.0:%s", self.port)

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
