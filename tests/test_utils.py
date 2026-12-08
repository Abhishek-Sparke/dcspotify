from __future__ import annotations

from bot.utils import (
    build_progress_bar,
    chunk_text_lines,
    clean_artist_name,
    clean_track_query,
    format_duration,
    is_url,
    normalize_track_key,
    parse_spotify_url,
)


def test_parse_spotify_url_variants() -> None:
    assert parse_spotify_url("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT?si=123") == (
        "track",
        "4cOdK2wGLETKBW3PvgPWqT",
    )
    assert parse_spotify_url("https://open.spotify.com/intl-en/playlist/37i9dQZF1DXcBWIGoYBM5M") == (
        "playlist",
        "37i9dQZF1DXcBWIGoYBM5M",
    )
    assert parse_spotify_url("spotify:album:4yP0hdKOZPNshxUOjY0cZj") == (
        "album",
        "4yP0hdKOZPNshxUOjY0cZj",
    )
    assert parse_spotify_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ") is None


def test_clean_track_query_strips_youtube_noise() -> None:
    title, artist = clean_track_query(
        "The Weeknd - Blinding Lights (Official Music Video) [4K]",
        "TheWeekndVEVO",
    )
    assert title == "Blinding Lights"
    assert artist == "The Weeknd"

    title2, artist2 = clean_track_query("Starboy (feat. Daft Punk) [Audio]", "The Weeknd - Topic")
    assert title2 == "Starboy"
    assert artist2 == "The Weeknd"

    title3, artist3 = clean_track_query(
        "7clouds - Calvin Harris - Outside (Lyrics) ft. Ellie Goulding",
        "7clouds",
    )
    assert title3 == "Outside"
    assert artist3 == "Calvin Harris"


def test_clean_artist_name() -> None:
    assert clean_artist_name("Coldplay - Topic") == "Coldplay"
    assert clean_artist_name("TaylorSwiftVEVO") == "TaylorSwift"


def test_normalize_track_key() -> None:
    k1 = normalize_track_key("Blinding Lights (Official Audio)", "The Weeknd")
    k2 = normalize_track_key("The Weeknd - Blinding Lights [Lyrics]", "")
    assert k1 == k2


def test_format_duration_and_progress_bar() -> None:
    assert format_duration(None) == "--:--"
    assert format_duration(65) == "1:05"
    assert format_duration(3661) == "1:01:01"

    bar = build_progress_bar(90, 180, length=10)
    assert "`1:30`" in bar
    assert "`3:00`" in bar
    assert "🔘" in bar
    assert build_progress_bar(10, None) == "🔴 LIVE"


def test_chunk_text_lines_respects_max_chars() -> None:
    text = "\n".join(f"Line number {i} with some words" for i in range(60))
    pages = chunk_text_lines(text, max_chars=200)
    assert len(pages) > 1
    assert all(len(page) <= 200 for page in pages)


def test_is_url() -> None:
    assert is_url("https://youtube.com/watch?v=123")
    assert not is_url("daft punk get lucky")
