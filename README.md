# Offline Video Library

A small, self-hosted library for videos you download with `yt-dlp`. Browse local files in your browser, search titles, watch videos, and keep playback history and playlists available offline. No frontend build or Python packages required.

## Quick start

Requirements: Python 3.10+, [`yt-dlp`](https://github.com/yt-dlp/yt-dlp), and `ffmpeg`/`ffprobe` for thumbnails and browser playback preparation. Install Python dependency with `python3 -m pip install -r requirements.txt`; install FFmpeg using your OS package manager.

```bash
python3 server.py
```

Open <http://127.0.0.1:8020>. Add downloaded videos under channel folders beside `server.py`; filenames must include YouTube ID in brackets, for example `20250131 - Video title [abcdefghijk].mkv`.

### Download channels

Copy the example list, then edit it to choose channels you want:

```bash
cp channels.example.json channels.json
```

Example list includes popular educational channels. `channels.json` stays local and is ignored by Git; remove entries you do not want downloading.

Download all configured channels, or pass URLs directly:

```bash
python3 download.py
python3 download.py https://www.youtube.com/@ExampleChannel
```

Downloads go into ignored channel folders, use an archive to avoid downloading videos twice, and stay untracked by Git. Use `--output-dir` to select another library location. Downloads follow YouTube channel uploads; playlist downloads are not enabled by default. Copy `channels.example.json` to ignored `channels.json` for custom folder-to-URL mappings. Existing folder mappings preserve folder names and avoid duplicating channel folders.

### Proxy

Proxy is optional. Set `YTDLP_PROXY` for both download and metadata sync, or pass `--proxy` on each command:

```bash
YTDLP_PROXY='socks5h://127.0.0.1:1080' python3 download.py
python3 sync.py --proxy 'socks5h://127.0.0.1:1080'
```

Supported schemes: `socks5://`, `socks5h://`, `http://`, `https://`. No proxy setting or credentials are stored in project files. Never commit proxy credentials.

### Refresh metadata

Run while online to cache channel details and playlist order for offline browsing:

```bash
python3 sync.py
```

Without a proxy, yt-dlp and curl use their normal network configuration. Requires `curl` for remote channel images.

## Screenshots

Captured from the running app with clearly synthetic sample video artwork. Screenshots demonstrate navigation and layout, not real downloaded channel content.

| Library | Channel |
| --- | --- |
| ![Library view, desktop](.github/screenshots/library-desktop.png) | ![Channel view, desktop](.github/screenshots/channel-desktop.png) |

| Playlist | Video player |
| --- | --- |
| ![Playlist view, desktop](.github/screenshots/playlist-desktop.png) | ![Video player, desktop](.github/screenshots/watch-desktop.png) |

![Library view, mobile](.github/screenshots/library-mobile.png)

## Features

- Local library scan; partial downloads and files without YouTube IDs are ignored.
- Search, channel pages, playlists, video playback, Watch later, and playback history.
- Byte-range media serving supports seeking. Original downloads remain unchanged.
- `ffmpeg` prepares unsupported formats and generates local thumbnails; prepared playback copies live under `~/.cache/youtube-mirror/playback/` by default.
- Metadata and user state stay in the ignored `.youtube-mirror/` runtime directory.

## Network safety

Server binds to `127.0.0.1` by default. For access from trusted LAN devices only, use `python3 server.py --host 0.0.0.0`. Server has no authentication. Do not expose it to public or untrusted networks.

## Checks

```bash
python3 -m py_compile server.py sync.py download.py check.py
python3 check.py
```

## Publish safely

This repository intentionally contains application source only. Downloaded media, channel configuration, metadata, thumbnails, and watch state belong outside Git. Review `git status` and `git diff` before publishing; never add downloaded videos, cookies, `.env` files, proxy credentials, or personal `channels.json` entries.

Licensed under the MIT License; see `LICENSE`.
