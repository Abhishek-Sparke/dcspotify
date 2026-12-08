# dcspotify — Free 24/7 Discord Music Bot (with Lyrics & Similar-Song Autoplay)

A complete, 100% free-resource Discord music bot built with Python (`discord.py`), `yt-dlp`, `ytmusicapi`, `LRCLIB`, and `imageio-ffmpeg`.

## Features
- **Full Playback Controls**: `/play` (song names, YouTube URLs/playlists, SoundCloud URLs, and Spotify track/album/playlist links), `/pause`, `/resume`, `/skip`, `/stop`, `/leave`, `/queue`, `/nowplaying`, `/shuffle`, `/remove`, `/clear`, `/volume`, and `/loop`.
- **Lyrics in Discord Embed Box (`/lyrics`)**:
  - Clean paginated embed box with **Prev / Next** buttons.
  - **Live Synced Lyrics** (`live: True` or click **🔴 Live Sync**): Automatically updates the embed box in real time while the song plays (powered by free [LRCLIB](https://lrclib.net/) — no API key needed).
- **Similar-Song Autoplay Radio (`/autoplay`)**:
  - Automatically queues similar tracks when the queue ends using YouTube Music's Up Next radio & YouTube Mix (no API keys required), while avoiding recently played repeats.
- **Interactive Player Box**:
  - Buttons right below the Now Playing card for Pause/Resume, Skip, Stop, Loop, Autoplay, Lyrics, Live Sync, and 24/7 Mode.
- **24/7 Ready**:
  - `/247` command keeps the bot connected in voice indefinitely.
  - `run_24_7.py` auto-restart supervisor with exponential backoff.
  - Built-in `/health` HTTP endpoint + `Dockerfile` + `docker-compose.yml` + `dcspotify.service` (`systemd`).
  - Automatic FFmpeg bundling via `imageio-ffmpeg` (works even if FFmpeg isn't installed globally).

---

## Quick Setup (100% Free)

### 1. Create a Discord Bot Token
1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) and click **New Application**.
2. Open the **Bot** tab -> click **Reset Token** and copy your token.
3. Under **OAuth2 -> URL Generator**:
   - Scopes: `bot`, `applications.commands`
   - Bot Permissions: `Connect`, `Speak`, `Send Messages`, `Embed Links`, `Read Message History`, `Use Application Commands`
4. Open the generated URL to invite the bot to your Discord server.

### 2. Configure `.env`
Copy `.env.example` to `.env`:
```powershell
Copy-Item .env.example .env
```
Paste your token into `.env`:
```env
DISCORD_TOKEN=your_actual_bot_token
```
*(Optional: set `DISCORD_GUILD_ID=your_server_id` for instant slash-command registration in your server.)*

### 3. Run Locally (Windows)
Double-click **`start_bot.bat`** or run:
```powershell
.venv\Scripts\python.exe run_24_7.py
```

---

## How to Run 24/7 for Free

1. **Always-On Free Cloud VPS (Recommended: Oracle Cloud Always Free VM)**:
   - Provision a free Ubuntu VM (Always Free tier), clone this folder, install Python + `ffmpeg`, create `.env`, and install `dcspotify.service` with `systemd`:
     ```bash
     sudo cp dcspotify.service /etc/systemd/system/dcspotify.service
     sudo systemctl daemon-reload
     sudo systemctl enable --now dcspotify
     ```
2. **Docker / Container Hosts (`docker-compose.yml`)**:
   ```bash
   docker compose up -d --build
   ```
   The container includes `restart: unless-stopped`, `ffmpeg`, and a `/health` endpoint on port `8080`.
3. **Note on YouTube Rate Limits on Cloud IPs**:
   - Some cloud datacenter IPs trigger YouTube's bot check. If that happens on a VPS, export a `cookies.txt` file and set `YTDLP_COOKIES_FILE=cookies.txt` in `.env`.

---

## Running Tests
```powershell
.venv\Scripts\pytest.exe -v
```
