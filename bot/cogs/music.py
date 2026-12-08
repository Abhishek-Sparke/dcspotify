from __future__ import annotations

import logging
import random

import discord
from discord import app_commands
from discord.ext import commands

from bot.config import BotConfig
from bot.models import LoopMode
from bot.player import GuildMusicPlayer
from bot.services.autoplay import AutoplayService
from bot.services.extractor import MediaExtractor
from bot.services.lyrics import LyricsService
from bot.ui import (
    BOT_COLOR,
    LyricsPaginatorView,
    PlayerControlView,
    QueuePaginatorView,
    build_lyrics_embed,
    build_now_playing_embed,
    build_queue_embed,
)
from bot.utils import chunk_text_lines, format_duration

logger = logging.getLogger(__name__)


class MusicCog(commands.Cog):
    """Slash commands for music playback, lyrics, similar-song autoplay, and 24/7 mode."""

    def __init__(
        self,
        bot: commands.Bot,
        config: BotConfig,
        extractor: MediaExtractor,
        lyrics_service: LyricsService,
        autoplay_service: AutoplayService,
    ) -> None:
        self.bot = bot
        self.config = config
        self.extractor = extractor
        self.lyrics_service = lyrics_service
        self.autoplay_service = autoplay_service
        self.players: dict[int, GuildMusicPlayer] = {}

    def get_player(self, guild: discord.Guild) -> GuildMusicPlayer:
        player = self.players.get(guild.id)
        if player is None or player._loop_task.done():
            player = GuildMusicPlayer(
                bot=self.bot,
                guild=guild,
                config=self.config,
                extractor=self.extractor,
                lyrics_service=self.lyrics_service,
                autoplay_service=self.autoplay_service,
            )
            self.players[guild.id] = player
        return player

    async def _ensure_voice(self, interaction: discord.Interaction) -> discord.VoiceClient | None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.followup.send("This command can only be used inside a server.", ephemeral=True)
            return None

        user_voice = interaction.user.voice
        if not user_voice or not user_voice.channel:
            await interaction.followup.send("Join a voice channel first!", ephemeral=True)
            return None

        target_channel = user_voice.channel
        if interaction.guild.me:
            perms = target_channel.permissions_for(interaction.guild.me)
            if not perms.connect or not perms.speak:
                await interaction.followup.send(
                    f"I need **Connect** and **Speak** permissions in {target_channel.mention} to play audio!",
                    ephemeral=True,
                )
                return None

        vc = interaction.guild.voice_client

        if isinstance(vc, discord.VoiceClient) and vc.is_connected():
            if vc.channel.id != target_channel.id:
                await interaction.followup.send(
                    f"I'm already playing in {vc.channel.mention}. Join me there!",
                    ephemeral=True,
                )
                return None
            return vc

        try:
            return await target_channel.connect(self_deaf=True)
        except Exception as exc:
            logger.exception("Failed connecting to voice channel: %s", exc)
            await interaction.followup.send(f"Couldn't connect to {target_channel.mention}: `{exc}`", ephemeral=True)
            return None

    async def _require_same_voice(self, interaction: discord.Interaction) -> GuildMusicPlayer | None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
            return None

        player = self.players.get(interaction.guild.id)
        vc = interaction.guild.voice_client
        if not player or not isinstance(vc, discord.VoiceClient) or not vc.is_connected():
            await interaction.response.send_message("I'm not connected to a voice channel right now.", ephemeral=True)
            return None

        user_voice = interaction.user.voice
        if not user_voice or not user_voice.channel or user_voice.channel.id != vc.channel.id:
            await interaction.response.send_message(
                f"You need to be in {vc.channel.mention} to control playback.",
                ephemeral=True,
            )
            return None

        return player

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if self.bot.user and member.id == self.bot.user.id:
            # Bot was disconnected from voice
            if before.channel is not None and after.channel is None:
                player = self.players.pop(member.guild.id, None)
                if player:
                    await player.disconnect()

    @app_commands.command(name="play", description="Play a song, YouTube link/playlist, or Spotify link")
    @app_commands.describe(query="Song name, YouTube URL, SoundCloud URL, or Spotify track/playlist/album link")
    async def play(self, interaction: discord.Interaction, query: str) -> None:
        await interaction.response.defer()
        vc = await self._ensure_voice(interaction)
        if not vc or not interaction.guild:
            return

        player = self.get_player(interaction.guild)
        if interaction.channel:
            player.text_channel = interaction.channel

        try:
            tracks = await self.extractor.resolve_query(
                query,
                requester_id=interaction.user.id,
                requester_name=interaction.user.display_name,
            )
        except Exception as exc:
            await interaction.followup.send(f"Could not load `{query}`: {exc}")
            return

        if not tracks:
            await interaction.followup.send(f"No playable results found for `{query}`.")
            return

        was_idle = player.current_track is None and not player.is_playing() and not player.is_paused()
        player.enqueue(tracks)

        if len(tracks) == 1:
            track = tracks[0]
            if was_idle:
                await interaction.followup.send(
                    f"🎶 Starting **{track.display_title}** (`{format_duration(track.duration)}`)..."
                )
            else:
                await interaction.followup.send(
                    f"➕ Queued **{track.display_title}** (`{format_duration(track.duration)}`)"
                )
        else:
            await interaction.followup.send(
                f"➕ Queued **{len(tracks)} tracks** (first: **{tracks[0].display_title}**)"
            )

    @app_commands.command(name="pause", description="Pause the current song")
    async def pause(self, interaction: discord.Interaction) -> None:
        player = await self._require_same_voice(interaction)
        if not player:
            return
        if player.pause():
            await interaction.response.send_message("⏸️ Paused playback.")
        else:
            await interaction.response.send_message("Nothing is currently playing.", ephemeral=True)

    @app_commands.command(name="resume", description="Resume the paused song")
    async def resume(self, interaction: discord.Interaction) -> None:
        player = await self._require_same_voice(interaction)
        if not player:
            return
        if player.resume():
            await interaction.response.send_message("▶️ Resumed playback.")
        else:
            await interaction.response.send_message("Playback is not paused.", ephemeral=True)

    @app_commands.command(name="skip", description="Skip the current song")
    async def skip(self, interaction: discord.Interaction) -> None:
        player = await self._require_same_voice(interaction)
        if not player:
            return
        if player.skip():
            await interaction.response.send_message("⏭️ Skipped the current track.")
        else:
            await interaction.response.send_message("Nothing is playing right now.", ephemeral=True)

    @app_commands.command(name="stop", description="Stop playback and clear the queue")
    async def stop(self, interaction: discord.Interaction) -> None:
        player = await self._require_same_voice(interaction)
        if not player:
            return
        player.stop_playback()
        await interaction.response.send_message("⏹️ Stopped playback and cleared the queue.")

    @app_commands.command(name="leave", description="Disconnect the bot from the voice channel")
    async def leave(self, interaction: discord.Interaction) -> None:
        player = await self._require_same_voice(interaction)
        if not player or not interaction.guild:
            return
        self.players.pop(interaction.guild.id, None)
        await player.disconnect()
        await interaction.response.send_message("👋 Disconnected from the voice channel.")

    @app_commands.command(name="nowplaying", description="Show the current song card with interactive controls")
    async def nowplaying(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Server only.", ephemeral=True)
            return
        player = self.players.get(interaction.guild.id)
        if not player or not player.current_track:
            await interaction.response.send_message("Nothing is playing right now.", ephemeral=True)
            return
        embed = build_now_playing_embed(player)
        view = PlayerControlView(player)
        await interaction.response.send_message(embed=embed, view=view)

    @app_commands.command(name="queue", description="Show the upcoming songs in the queue")
    async def queue(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Server only.", ephemeral=True)
            return
        player = self.players.get(interaction.guild.id)
        if not player or (not player.current_track and not player.queue):
            await interaction.response.send_message("The queue is currently empty.", ephemeral=True)
            return
        embed, _ = build_queue_embed(player, 0)
        view = QueuePaginatorView(player)
        await interaction.response.send_message(embed=embed, view=view)

    @app_commands.command(name="shuffle", description="Shuffle the upcoming queue")
    async def shuffle(self, interaction: discord.Interaction) -> None:
        player = await self._require_same_voice(interaction)
        if not player:
            return
        if len(player.queue) < 2:
            await interaction.response.send_message("Need at least 2 tracks in the queue to shuffle.", ephemeral=True)
            return
        items = list(player.queue)
        random.shuffle(items)
        player.queue.clear()
        player.queue.extend(items)
        await interaction.response.send_message(f"🔀 Shuffled **{len(items)}** tracks in the queue.")

    @app_commands.command(name="remove", description="Remove a specific track number from the queue")
    @app_commands.describe(position="Track number from /queue (1, 2, 3...)")
    async def remove(self, interaction: discord.Interaction, position: app_commands.Range[int, 1, 500]) -> None:
        player = await self._require_same_voice(interaction)
        if not player:
            return
        if position > len(player.queue):
            await interaction.response.send_message(f"Queue only has {len(player.queue)} track(s).", ephemeral=True)
            return
        items = list(player.queue)
        removed = items.pop(position - 1)
        player.queue.clear()
        player.queue.extend(items)
        await interaction.response.send_message(f"🗑️ Removed **{removed.display_title}** from position `{position}`.")

    @app_commands.command(name="clear", description="Clear all upcoming tracks without stopping the current song")
    async def clear(self, interaction: discord.Interaction) -> None:
        player = await self._require_same_voice(interaction)
        if not player:
            return
        count = len(player.queue)
        player.queue.clear()
        await interaction.response.send_message(f"🧹 Cleared **{count}** queued track(s).")

    @app_commands.command(name="volume", description="Set playback volume (1-150%)")
    @app_commands.describe(level="Volume percentage between 1 and 150")
    async def volume(self, interaction: discord.Interaction, level: app_commands.Range[int, 1, 150]) -> None:
        player = await self._require_same_voice(interaction)
        if not player:
            return
        new_vol = player.set_volume(level)
        await interaction.response.send_message(f"🔊 Volume set to **{new_vol}%**.")

    @app_commands.command(name="loop", description="Set repeat mode (off, track, or queue)")
    @app_commands.describe(mode="Loop mode")
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="Off", value="off"),
            app_commands.Choice(name="Track (repeat current song)", value="track"),
            app_commands.Choice(name="Queue (repeat whole queue)", value="queue"),
        ]
    )
    async def loop(self, interaction: discord.Interaction, mode: app_commands.Choice[str]) -> None:
        player = await self._require_same_voice(interaction)
        if not player:
            return
        player.loop_mode = LoopMode(mode.value)
        await interaction.response.send_message(f"🔁 Loop mode set to **{mode.name}**.")

    @app_commands.command(name="autoplay", description="Toggle Autoplay Radio to automatically queue similar songs")
    async def autoplay(self, interaction: discord.Interaction) -> None:
        player = await self._require_same_voice(interaction)
        if not player:
            return
        player.autoplay = not player.autoplay
        state = "ON — I'll automatically queue similar songs when the queue finishes." if player.autoplay else "OFF."
        await interaction.response.send_message(f"📻 Autoplay Radio is now **{state}**")

    @app_commands.command(name="247", description="Toggle 24/7 mode so the bot stays in the voice channel even when idle")
    async def mode_247(self, interaction: discord.Interaction) -> None:
        player = await self._require_same_voice(interaction)
        if not player:
            return
        player.stay_24_7 = not player.stay_24_7
        state = "ON — I'll stay in this voice channel 24/7 until `/leave` is used." if player.stay_24_7 else "OFF — I'll auto-disconnect when idle."
        await interaction.response.send_message(f"🕒 24/7 Mode is now **{state}**")

    @app_commands.command(name="lyrics", description="Show lyrics in an embed box (supports live synced lyrics!)")
    @app_commands.describe(
        query="Optional song name (defaults to the currently playing track)",
        live="Show live auto-updating synced lyrics for the current track",
    )
    async def lyrics(
        self,
        interaction: discord.Interaction,
        query: str | None = None,
        live: bool = False,
    ) -> None:
        await interaction.response.defer()
        player = self.players.get(interaction.guild.id) if interaction.guild else None
        current_track = player.current_track if player else None

        if query:
            title, artist = query.strip(), ""
            target_track = None
            thumb = None
        elif current_track:
            title, artist = current_track.title, current_track.artist
            target_track = current_track
            thumb = current_track.thumbnail
        else:
            await interaction.followup.send("No song is currently playing. Pass a `query` like `/lyrics Blinding Lights`.")
            return

        result = await self.lyrics_service.fetch_lyrics(title, artist)
        if not result:
            display = query or (current_track.display_title if current_track else title)
            await interaction.followup.send(f"Could not find lyrics for **{display}**.")
            return

        if live and player and target_track is not None:
            if not result.has_synced:
                await interaction.followup.send(
                    "No timestamped synced lyrics were available for this song—showing full lyrics instead."
                )
            else:
                await player.start_live_lyrics(interaction.channel, result, target_track)
                await interaction.followup.send("🔴 Started live synced lyrics below!", ephemeral=True)
                return

        pages = chunk_text_lines(result.plain_lyrics, max_chars=900)
        view = LyricsPaginatorView(
            result,
            pages,
            player=player,
            track=target_track,
            thumbnail=thumb,
        )
        embed = build_lyrics_embed(result, pages[0], 0, len(pages), thumb)
        await interaction.followup.send(embed=embed, view=view)
