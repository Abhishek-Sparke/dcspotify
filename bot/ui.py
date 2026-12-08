from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from bot.models import LyricsResult, Track
from bot.services.lyrics import format_synced_window
from bot.utils import build_progress_bar, format_duration

if TYPE_CHECKING:
    from bot.player import GuildMusicPlayer

BOT_COLOR = discord.Color.from_rgb(30, 215, 96)  # Spotify-inspired green
LYRICS_COLOR = discord.Color.from_rgb(88, 101, 242)


def build_now_playing_embed(player: GuildMusicPlayer) -> discord.Embed:
    track = player.current_track
    if not track:
        return discord.Embed(
            description="Nothing playing. Use `/play <song or link>`!",
            color=BOT_COLOR,
        )

    status_icon = "⏸️" if player.is_paused() else ("📻" if track.is_autoplay else "🎶")
    elapsed = player.get_elapsed()
    progress = build_progress_bar(elapsed, track.duration, length=12)

    embed = discord.Embed(color=BOT_COLOR)
    track_url = track.webpage_url if track.webpage_url.startswith("http") else None
    thumb_url = track.thumbnail if track.thumbnail and track.thumbnail.startswith("http") else None
    embed.set_author(
        name=f"{status_icon} {track.display_title}"[:256],
        url=track_url,
        icon_url=thumb_url,
    )

    lyrics = player.current_lyrics
    if lyrics and lyrics.has_synced:
        window = format_synced_window(lyrics.synced_lines, elapsed, before=1, after=2)
        embed.description = f"{window}\n\n{progress}"
    else:
        embed.description = progress

    loop_label = {"off": "Off", "track": "Track", "queue": "Queue"}[player.loop_mode.value]
    extras = []
    if loop_label != "Off":
        extras.append(f"Loop: {loop_label}")
    if player.autoplay:
        extras.append("Autoplay: On")
    if player.stay_24_7:
        extras.append("24/7: On")
    extra_str = f" • {' • '.join(extras)}" if extras else ""

    embed.set_footer(
        text=f"Vol {player.volume}% • Queue {len(player.queue)}{extra_str} • {track.requester_name}"
    )
    return embed


def build_queue_embed(player: GuildMusicPlayer, page: int, items_per_page: int = 8) -> tuple[discord.Embed, int]:
    tracks = list(player.queue)
    total_pages = max(1, (len(tracks) + items_per_page - 1) // items_per_page)
    safe_page = max(0, min(page, total_pages - 1))

    embed = discord.Embed(title=f"Queue — {player.guild.name}", color=BOT_COLOR)

    if player.current_track:
        cur = player.current_track
        embed.add_field(
            name="Now Playing",
            value=f"**{cur.display_title}** (`{format_duration(cur.duration)}`)",
            inline=False,
        )

    if not tracks:
        embed.description = "Queue is empty." + (
            " **Autoplay** will pick a similar song next." if player.autoplay else ""
        )
    else:
        start = safe_page * items_per_page
        slice_tracks = tracks[start : start + items_per_page]
        lines = [
            f"`{start + idx + 1}.` **{t.display_title}** (`{format_duration(t.duration)}`)"
            for idx, t in enumerate(slice_tracks)
        ]
        embed.description = "\n".join(lines)

    embed.set_footer(
        text=f"Page {safe_page + 1}/{total_pages} • {len(tracks)} queued • Loop: {player.loop_mode.value.title()}"
    )
    return embed, total_pages


def build_lyrics_embed(
    lyrics: LyricsResult,
    page_text: str,
    page: int,
    total_pages: int,
    thumbnail: str | None = None,
) -> discord.Embed:
    heading = f"{lyrics.artist} - {lyrics.title}" if lyrics.artist else lyrics.title
    embed = discord.Embed(
        description=page_text,
        color=LYRICS_COLOR,
    )
    lyrics_url = lyrics.url if lyrics.url and lyrics.url.startswith("http") else None
    thumb_url = thumbnail if thumbnail and thumbnail.startswith("http") else None
    embed.set_author(
        name=f"🎤 {heading}"[:256],
        url=lyrics_url,
        icon_url=thumb_url,
    )
    embed.set_footer(text=f"{lyrics.source} • Page {page + 1}/{total_pages}")
    return embed


def build_live_lyrics_embed(
    lyrics: LyricsResult,
    window_text: str,
    elapsed: float,
    total: int | None,
    thumbnail: str | None = None,
) -> discord.Embed:
    heading = f"{lyrics.artist} - {lyrics.title}" if lyrics.artist else lyrics.title
    embed = discord.Embed(
        description=f"{window_text}\n\n{build_progress_bar(elapsed, total, length=12)}",
        color=BOT_COLOR,
    )
    thumb_url = thumbnail if thumbnail and thumbnail.startswith("http") else None
    embed.set_author(
        name=f"🔴 {heading}"[:256],
        icon_url=thumb_url,
    )
    embed.set_footer(text=f"{lyrics.source} • Live synced")
    return embed


async def _ensure_same_voice(interaction: discord.Interaction, player: GuildMusicPlayer) -> bool:
    vc = player.voice_client
    user_voice = interaction.user.voice if isinstance(interaction.user, discord.Member) else None
    if vc and vc.is_connected():
        if not user_voice or not user_voice.channel or user_voice.channel.id != vc.channel.id:
            await interaction.response.send_message(
                f"Join {vc.channel.mention} to use these controls.",
                ephemeral=True,
            )
            return False
    elif not user_voice or not user_voice.channel:
        await interaction.response.send_message("Join a voice channel first!", ephemeral=True)
        return False
    return True


class LyricsPaginatorView(discord.ui.View):
    def __init__(
        self,
        lyrics: LyricsResult,
        pages: list[str],
        player: GuildMusicPlayer | None = None,
        track: Track | None = None,
        thumbnail: str | None = None,
    ) -> None:
        super().__init__(timeout=300)
        self.lyrics = lyrics
        self.pages = pages
        self.player = player
        self.track = track
        self.thumbnail = thumbnail
        self.page = 0
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= len(self.pages) - 1
        self.page_indicator.label = f"{self.page + 1}/{len(self.pages)}"
        can_live = bool(
            self.lyrics.has_synced
            and self.player is not None
            and self.track is not None
            and self.player.current_track is self.track
        )
        self.live_sync_button.disabled = not can_live

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.page = max(0, self.page - 1)
        self._sync_buttons()
        embed = build_lyrics_embed(self.lyrics, self.pages[self.page], self.page, len(self.pages), self.thumbnail)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.secondary, disabled=True)
    async def page_indicator(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.page = min(len(self.pages) - 1, self.page + 1)
        self._sync_buttons()
        embed = build_lyrics_embed(self.lyrics, self.pages[self.page], self.page, len(self.pages), self.thumbnail)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Sync", emoji="🔴", style=discord.ButtonStyle.success)
    async def live_sync_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not self.player or not self.track or self.player.current_track is not self.track:
            await interaction.response.send_message("Live sync is only available for the current song.", ephemeral=True)
            return
        if not self.lyrics.has_synced:
            await interaction.response.send_message("No synced lyrics found for this song.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await self.player.start_live_lyrics(interaction.channel, self.lyrics, self.track)
        await interaction.followup.send("Live synced lyrics started!", ephemeral=True)


class QueuePaginatorView(discord.ui.View):
    def __init__(self, player: GuildMusicPlayer) -> None:
        super().__init__(timeout=180)
        self.player = player
        self.page = 0
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        _, total_pages = build_queue_embed(self.player, self.page)
        self.page = max(0, min(self.page, total_pages - 1))
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= total_pages - 1
        self.page_indicator.label = f"{self.page + 1}/{total_pages}"

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.page = max(0, self.page - 1)
        self._sync_buttons()
        embed, _ = build_queue_embed(self.player, self.page)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.secondary, disabled=True)
    async def page_indicator(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.page += 1
        self._sync_buttons()
        embed, _ = build_queue_embed(self.player, self.page)
        await interaction.response.edit_message(embed=embed, view=self)


class PlayerControlView(discord.ui.View):
    """Single compact row of 5 player controls."""

    def __init__(self, player: GuildMusicPlayer) -> None:
        super().__init__(timeout=None)
        self.player = player
        self._refresh_labels()

    def _refresh_labels(self) -> None:
        self.pause_resume_btn.label = "Resume" if self.player.is_paused() else "Pause"
        self.autoplay_btn.label = "Auto: On" if self.player.autoplay else "Auto"
        self.autoplay_btn.style = discord.ButtonStyle.success if self.player.autoplay else discord.ButtonStyle.secondary

    @discord.ui.button(label="Pause", emoji="⏯️", style=discord.ButtonStyle.primary, row=0)
    async def pause_resume_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await _ensure_same_voice(interaction, self.player):
            return
        if self.player.is_paused():
            self.player.resume()
        else:
            self.player.pause()
        self._refresh_labels()
        await interaction.response.edit_message(embed=build_now_playing_embed(self.player), view=self)

    @discord.ui.button(label="Skip", emoji="⏭️", style=discord.ButtonStyle.secondary, row=0)
    async def skip_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await _ensure_same_voice(interaction, self.player):
            return
        if self.player.skip():
            await interaction.response.send_message("⏭️ Skipped.", ephemeral=True)
        else:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)

    @discord.ui.button(label="Stop", emoji="⏹️", style=discord.ButtonStyle.danger, row=0)
    async def stop_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await _ensure_same_voice(interaction, self.player):
            return
        self.player.stop_playback()
        await interaction.response.send_message("⏹️ Stopped & cleared queue.", ephemeral=True)

    @discord.ui.button(label="Auto", emoji="📻", style=discord.ButtonStyle.secondary, row=0)
    async def autoplay_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await _ensure_same_voice(interaction, self.player):
            return
        self.player.autoplay = not self.player.autoplay
        self._refresh_labels()
        await interaction.response.edit_message(embed=build_now_playing_embed(self.player), view=self)

    @discord.ui.button(label="Lyrics", emoji="🎤", style=discord.ButtonStyle.secondary, row=0)
    async def lyrics_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        track = self.player.current_track
        if not track:
            await interaction.response.send_message("No track is currently playing.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        lyrics = self.player.current_lyrics or await self.player.lyrics_service.fetch_lyrics(track.title, track.artist)
        if not lyrics:
            await interaction.followup.send(f"No lyrics found for **{track.display_title}**.", ephemeral=True)
            return
        from bot.utils import chunk_text_lines

        pages = chunk_text_lines(lyrics.plain_lyrics, max_chars=900)
        view = LyricsPaginatorView(lyrics, pages, player=self.player, track=track, thumbnail=track.thumbnail)
        embed = build_lyrics_embed(lyrics, pages[0], 0, len(pages), track.thumbnail)
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)
