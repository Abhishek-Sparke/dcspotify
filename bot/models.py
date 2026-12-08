from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class LoopMode(str, Enum):
    OFF = "off"
    TRACK = "track"
    QUEUE = "queue"


@dataclass
class Track:
    title: str
    artist: str
    webpage_url: str
    duration: int | None = None
    thumbnail: str | None = None
    video_id: str | None = None
    source: str = "youtube"
    requester_id: int | None = None
    requester_name: str = "Autoplay"
    is_autoplay: bool = False
    # If True, webpage_url is actually a search query that needs yt-dlp resolution before playback
    needs_search_resolution: bool = False
    cached_stream_url: str | None = None
    cached_headers: dict[str, str] = field(default_factory=dict)
    stream_expires_at: float = 0.0

    @property
    def display_title(self) -> str:
        if not self.artist:
            return self.title
        lower_title = self.title.lower()
        lower_artist = self.artist.lower()
        if lower_artist in lower_title:
            return self.title
        return f"{self.artist} - {self.title}"


@dataclass(frozen=True)
class SyncedLine:
    timestamp: float
    text: str


@dataclass
class LyricsResult:
    title: str
    artist: str
    plain_lyrics: str
    synced_lines: list[SyncedLine] = field(default_factory=list)
    source: str = "LRCLIB"
    url: str | None = None

    @property
    def has_synced(self) -> bool:
        return len(self.synced_lines) > 0
