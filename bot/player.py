from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import TYPE_CHECKING

import discord

from bot.config import BotConfig
from bot.models import LoopMode, LyricsResult, Track
from bot.services.autoplay import AutoplayService
from bot.services.extractor import MediaExtractor
from bot.services.lyrics import LyricsService, format_synced_window
from bot.utils import normalize_track_key

if TYPE_CHECKING:
    from discord.ext import commands

logger = logging.getLogger(__name__)


class GuildMusicPlayer:
    """Manages audio playback, queue, loop, autoplay, 24/7 mode, and live lyrics for one guild."""

    def __init__(
        self,
        bot: commands.Bot,
        guild: discord.Guild,
        config: BotConfig,
        extractor: MediaExtractor,
        lyrics_service: LyricsService,
        autoplay_service: AutoplayService,
    ) -> None:
        self.bot = bot
        self.guild = guild
        self.config = config
        self.extractor = extractor
        self.lyrics_service = lyrics_service
        self.autoplay_service = autoplay_service

        self.queue: deque[Track] = deque()
        self.current_track: Track | None = None
        self.last_track: Track | None = None
        self.text_channel: discord.abc.Messageable | None = None

        self.volume: int = config.default_volume
        self.loop_mode: LoopMode = LoopMode.OFF
        self.autoplay: bool = False
        self.stay_24_7: bool = False

        self.recent_keys: deque[str] = deque(maxlen=30)
        self.recent_ids: deque[str] = deque(maxlen=30)

        self._new_track_event = asyncio.Event()
        self._track_done_event = asyncio.Event()
        self._skip_requested: bool = False
        self._stop_requested: bool = False
        self._playback_error: Exception | None = None

        self._track_started_at: float | None = None
        self._paused_at: float | None = None
        self._total_paused_seconds: float = 0.0

        self.now_playing_message: discord.Message | None = None
        self.current_lyrics: LyricsResult | None = None
        self._np_sync_task: asyncio.Task[None] | None = None
        self._live_lyrics_task: asyncio.Task[None] | None = None
        self._live_lyrics_message: discord.Message | None = None

        self._loop_task: asyncio.Task[None] = bot.loop.create_task(
            self._player_loop(),
            name=f"player-loop-{guild.id}",
        )

    @property
    def voice_client(self) -> discord.VoiceClient | None:
        vc = self.guild.voice_client
        if isinstance(vc, discord.VoiceClient):
            return vc
        return None

    def is_playing(self) -> bool:
        vc = self.voice_client
        return bool(vc and vc.is_playing())

    def is_paused(self) -> bool:
        vc = self.voice_client
        return bool(vc and vc.is_paused())

    def get_elapsed(self) -> float:
        if self.current_track is None:
            return 0.0
        vc = self.voice_client
        audio_player = getattr(vc, "_player", None) if vc else None
        loops = getattr(audio_player, "loops", 0) if audio_player else 0
        if isinstance(loops, int) and loops > 0:
            return loops * 0.02
        if self._track_started_at is None:
            return 0.0
        end_ref = self._paused_at if self._paused_at is not None else time.monotonic()
        return max(0.0, end_ref - self._track_started_at - self._total_paused_seconds)

    def set_volume(self, volume: int) -> int:
        clamped = max(1, min(150, volume))
        self.volume = clamped
        vc = self.voice_client
        if vc and isinstance(vc.source, discord.PCMVolumeTransformer):
            vc.source.volume = clamped / 100.0
        return clamped

    def cycle_loop(self) -> LoopMode:
        order = [LoopMode.OFF, LoopMode.TRACK, LoopMode.QUEUE]
        idx = (order.index(self.loop_mode) + 1) % len(order)
        self.loop_mode = order[idx]
        return self.loop_mode

    def enqueue(self, tracks: list[Track]) -> None:
        for track in tracks:
            self.queue.append(track)
        self._new_track_event.set()

    def pause(self) -> bool:
        vc = self.voice_client
        if vc and vc.is_playing():
            vc.pause()
            self._paused_at = time.monotonic()
            return True
        return False

    def resume(self) -> bool:
        vc = self.voice_client
        if vc and vc.is_paused():
            vc.resume()
            if self._paused_at is not None:
                self._total_paused_seconds += time.monotonic() - self._paused_at
                self._paused_at = None
            return True
        return False

    def skip(self) -> bool:
        vc = self.voice_client
        if vc and (vc.is_playing() or vc.is_paused()):
            self._skip_requested = True
            vc.stop()
            return True
        return False

    def stop_playback(self) -> None:
        self._stop_requested = True
        self.queue.clear()
        self.loop_mode = LoopMode.OFF
        self.stop_live_lyrics()
        vc = self.voice_client
        if vc and (vc.is_playing() or vc.is_paused()):
            vc.stop()

    def notify_wakeup(self) -> None:
        self._new_track_event.set()

    def _record_history(self, track: Track) -> None:
        key = normalize_track_key(track.title, track.artist)
        if key:
            self.recent_keys.append(key)
        if track.video_id:
            self.recent_ids.append(track.video_id)

    def _on_track_end(self, error: Exception | None) -> None:
        self._playback_error = error
        self._track_done_event.set()

    async def _next_track(self) -> Track | None:
        if self.queue:
            return self.queue.popleft()

        if self.autoplay and self.last_track and not self._stop_requested:
            try:
                similar = await self.autoplay_service.get_similar_track(
                    self.last_track,
                    set(self.recent_keys),
                    set(self.recent_ids),
                )
                if similar:
                    return similar
            except Exception as exc:
                logger.warning("Autoplay lookup failed in guild %s: %s", self.guild.id, exc)

        return None

    async def _wait_for_queue_or_timeout(self) -> bool:
        """Wait until a track is queued (or autoplay/24-7 triggers). Return False to disconnect."""
        while not self.queue:
            self._new_track_event.clear()
            if self.stay_24_7:
                await self._new_track_event.wait()
                return True
            try:
                await asyncio.wait_for(
                    self._new_track_event.wait(),
                    timeout=self.config.auto_disconnect_seconds,
                )
                return True
            except asyncio.TimeoutError:
                if not self.queue:
                    return False
        return True

    async def _send_text(self, content: str | None = None, *, embed: discord.Embed | None = None, view: discord.ui.View | None = None) -> discord.Message | None:
        if not self.text_channel:
            return None
        try:
            return await self.text_channel.send(content=content, embed=embed, view=view)
        except Exception as exc:
            logger.debug("Failed sending message to guild %s text channel: %s", self.guild.id, exc)
            return None

    async def _player_loop(self) -> None:
        from bot.ui import PlayerControlView, build_now_playing_embed

        try:
            while True:
                self._stop_requested = False
                track = await self._next_track()

                if track is None:
                    should_continue = await self._wait_for_queue_or_timeout()
                    if not should_continue:
                        await self._send_text("Disconnected due to inactivity. Use `/247` to keep me in voice 24/7.")
                        await self.disconnect()
                        return
                    continue

                vc = self.voice_client
                if not vc or not vc.is_connected():
                    # Wait briefly in case reconnect is in progress
                    await asyncio.sleep(1.5)
                    vc = self.voice_client
                    if not vc or not vc.is_connected():
                        self.queue.appendleft(track)
                        await self._wait_for_queue_or_timeout()
                        continue

                try:
                    stream_url, headers = await self.extractor.resolve_stream(track)
                except Exception as exc:
                    logger.warning("Stream resolution failed for %s: %s", track.display_title, exc)
                    await self._send_text(f"Skipping **{track.display_title}** — couldn't load audio stream.")
                    continue

                self.current_track = track
                self.last_track = track
                self.current_lyrics = None
                self._record_history(track)
                self._skip_requested = False
                self._playback_error = None
                self._track_done_event.clear()

                before_opts = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -threads 1 -probesize 32768 -analyzeduration 0 -nostdin"
                ua = headers.get("User-Agent")
                if ua:
                    safe_ua = ua.replace('"', "")
                    before_opts += f' -user_agent "{safe_ua}"'

                audio_source = discord.FFmpegPCMAudio(
                    stream_url,
                    executable=self.config.ffmpeg_executable,
                    before_options=before_opts,
                    options="-vn",
                )
                volume_source = discord.PCMVolumeTransformer(audio_source, volume=self.volume / 100.0)

                self._track_started_at = time.monotonic()
                self._paused_at = None
                self._total_paused_seconds = 0.0

                me_voice = self.guild.me.voice if self.guild.me else None
                conn_state = getattr(vc, "_connection", None)

                # Wait briefly for Discord's DAVE E2EE MLS handshake to finish before first audio frame
                if conn_state and getattr(conn_state, "dave_protocol_version", 0) > 0 and not getattr(conn_state, "can_encrypt", False):
                    for _ in range(20):
                        await asyncio.sleep(0.1)
                        if getattr(conn_state, "can_encrypt", False):
                            break

                dave_sess = getattr(conn_state, "dave_session", None)
                runner = getattr(conn_state, "_runner", None)
                runner_exc = runner.exception() if runner and runner.done() and not runner.cancelled() else None
                logger.info(
                    "Starting playback in guild %s (%s): source=%s vol=%s%% mute=%s suppress=%s dave_ver=%s can_encrypt=%s dave_status=%s epoch=%s runner_done=%s runner_exc=%r",
                    self.guild.id,
                    track.display_title,
                    track.source,
                    self.volume,
                    getattr(me_voice, "mute", None),
                    getattr(me_voice, "suppress", None),
                    getattr(conn_state, "dave_protocol_version", None),
                    getattr(conn_state, "can_encrypt", None),
                    getattr(dave_sess, "status", None),
                    getattr(dave_sess, "epoch", None),
                    runner.done() if runner else None,
                    runner_exc,
                )

                if me_voice and (me_voice.mute or me_voice.suppress):
                    await self._send_text(
                        "⚠️ I am currently server-muted or suppressed in this voice channel—unmute me so you can hear the audio!"
                    )

                vc.play(
                    volume_source,
                    after=lambda err: self.bot.loop.call_soon_threadsafe(self._on_track_end, err),
                )

                embed = build_now_playing_embed(self)
                view = PlayerControlView(self)
                self.now_playing_message = await self._send_text(embed=embed, view=view)
                if self.now_playing_message:
                    self._start_now_playing_sync(track, self.now_playing_message)

                await self._track_done_event.wait()
                self._stop_now_playing_sync()
                self.stop_live_lyrics()

                if self._playback_error:
                    logger.warning("Playback error in guild %s: %s", self.guild.id, self._playback_error)
                    track.cached_stream_url = None

                finished_track = self.current_track
                self.current_track = None
                self.current_lyrics = None
                self._track_started_at = None
                self._paused_at = None
                self._total_paused_seconds = 0.0

                if not self._stop_requested and finished_track is not None:
                    if self.loop_mode == LoopMode.TRACK and not self._skip_requested:
                        self.queue.appendleft(finished_track)
                    elif self.loop_mode == LoopMode.QUEUE:
                        self.queue.append(finished_track)

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Unhandled error in player loop for guild %s: %s", self.guild.id, exc)

    def _stop_now_playing_sync(self) -> None:
        if self._np_sync_task and not self._np_sync_task.done():
            self._np_sync_task.cancel()
        self._np_sync_task = None

    def _start_now_playing_sync(self, track: Track, msg: discord.Message) -> None:
        from bot.ui import build_now_playing_embed

        self._stop_now_playing_sync()

        async def _sync_loop() -> None:
            try:
                try:
                    self.current_lyrics = await self.lyrics_service.fetch_lyrics(track.title, track.artist)
                except Exception as exc:
                    logger.debug("Background lyrics lookup failed for %s: %s", track.display_title, exc)
                    self.current_lyrics = None

                last_desc = None
                logged_dave_recheck = False
                while self.current_track is track and self.now_playing_message is msg:
                    if not logged_dave_recheck and self.get_elapsed() >= 2.0:
                        logged_dave_recheck = True
                        vc = self.voice_client
                        conn_state = getattr(vc, "_connection", None) if vc else None
                        if conn_state:
                            dave_sess = getattr(conn_state, "dave_session", None)
                            logger.info(
                                "Playback DAVE check guild %s: dave_ver=%s can_encrypt=%s status=%s epoch=%s",
                                self.guild.id,
                                getattr(conn_state, "dave_protocol_version", None),
                                getattr(conn_state, "can_encrypt", None),
                                getattr(dave_sess, "status", None),
                                getattr(dave_sess, "epoch", None),
                            )

                    if not self.is_paused():
                        embed = build_now_playing_embed(self)
                        if embed.description != last_desc:
                            last_desc = embed.description
                            try:
                                await msg.edit(embed=embed)
                            except discord.NotFound:
                                break
                            except discord.HTTPException:
                                pass
                    await asyncio.sleep(2.0)
            except asyncio.CancelledError:
                return

        self._np_sync_task = self.bot.loop.create_task(
            _sync_loop(),
            name=f"np-sync-{self.guild.id}",
        )

    def stop_live_lyrics(self) -> None:
        if self._live_lyrics_task and not self._live_lyrics_task.done():
            self._live_lyrics_task.cancel()
        self._live_lyrics_task = None
        self._live_lyrics_message = None

    async def start_live_lyrics(
        self,
        channel: discord.abc.Messageable,
        lyrics: LyricsResult,
        track: Track,
    ) -> discord.Message | None:
        from bot.ui import build_live_lyrics_embed

        self.stop_live_lyrics()
        if not lyrics.has_synced:
            return None

        elapsed = self.get_elapsed()
        window = format_synced_window(lyrics.synced_lines, elapsed)
        embed = build_live_lyrics_embed(lyrics, window, elapsed, track.duration, track.thumbnail)
        msg = await channel.send(embed=embed)
        self._live_lyrics_message = msg

        async def _updater() -> None:
            last_window = window
            try:
                while (
                    self.current_track is track
                    and self._live_lyrics_message is msg
                ):
                    await asyncio.sleep(2.5)
                    if self.current_track is not track:
                        break
                    if self.is_paused():
                        continue
                    cur_elapsed = self.get_elapsed()
                    cur_window = format_synced_window(lyrics.synced_lines, cur_elapsed)
                    if cur_window != last_window:
                        last_window = cur_window
                        updated_embed = build_live_lyrics_embed(
                            lyrics,
                            cur_window,
                            cur_elapsed,
                            track.duration,
                            track.thumbnail,
                        )
                        try:
                            await msg.edit(embed=updated_embed)
                        except discord.NotFound:
                            break
                        except discord.HTTPException:
                            await asyncio.sleep(3.0)
            except asyncio.CancelledError:
                return

        self._live_lyrics_task = self.bot.loop.create_task(
            _updater(),
            name=f"live-lyrics-{self.guild.id}",
        )
        return msg

    async def disconnect(self) -> None:
        self._stop_now_playing_sync()
        self.stop_live_lyrics()
        self.queue.clear()
        self.current_track = None
        vc = self.voice_client
        if vc and vc.is_connected():
            try:
                await vc.disconnect(force=True)
            except Exception:
                pass
        if not self._loop_task.done():
            current = asyncio.current_task()
            if current is not self._loop_task:
                self._loop_task.cancel()
