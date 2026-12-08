from __future__ import annotations

import os
import shutil
from dataclasses import dataclass

from dotenv import load_dotenv


def find_ffmpeg_executable() -> str:
    """Resolve FFmpeg binary from env, system PATH, or imageio-ffmpeg fallback."""
    env_path = os.getenv("FFMPEG_PATH", "").strip()
    if env_path:
        return env_path

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


@dataclass(frozen=True)
class BotConfig:
    discord_token: str
    discord_guild_id: int | None
    default_volume: int
    auto_disconnect_seconds: int
    max_playlist_items: int
    health_port: int
    genius_api_token: str | None
    ytdlp_cookies_file: str | None
    ffmpeg_executable: str

    @classmethod
    def from_env(cls) -> BotConfig:
        load_dotenv()

        token = os.getenv("DISCORD_TOKEN", "").strip()
        guild_raw = os.getenv("DISCORD_GUILD_ID", "").strip()
        guild_id = int(guild_raw) if guild_raw.isdigit() else None

        def _int_env(name: str, default: int, minimum: int = 0) -> int:
            raw = os.getenv(name, "").strip()
            if not raw:
                return default
            try:
                return max(minimum, int(raw))
            except ValueError:
                return default

        cookies = os.getenv("YTDLP_COOKIES_FILE", "").strip() or None
        cookies_b64 = os.getenv("YTDLP_COOKIES_B64", "").strip()
        if cookies_b64:
            import base64
            from pathlib import Path

            target_path = Path(cookies or "cookies.txt")
            try:
                target_path.write_bytes(base64.b64decode(cookies_b64))
                cookies = str(target_path)
            except Exception:
                pass

        genius = os.getenv("GENIUS_API_TOKEN", "").strip() or None

        return cls(
            discord_token=token,
            discord_guild_id=guild_id,
            default_volume=min(150, _int_env("DEFAULT_VOLUME", 80, 1)),
            auto_disconnect_seconds=_int_env("AUTO_DISCONNECT_SECONDS", 300, 10),
            max_playlist_items=min(200, _int_env("MAX_PLAYLIST_ITEMS", 50, 1)),
            health_port=_int_env("HEALTH_PORT", 8080, 0),
            genius_api_token=genius,
            ytdlp_cookies_file=cookies,
            ffmpeg_executable=find_ffmpeg_executable(),
        )
