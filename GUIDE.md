# User guide

## Library folders

Each non-hidden folder beside `server.py` is treated as a channel. Supported video extensions: `.mkv`, `.mp4`, `.webm`, `.m4v`, `.mov`. Filenames need an 11-character YouTube ID in square brackets. Partial files are ignored. `channels.json` maps folder names to YouTube URLs; file is local and ignored by Git. Start with `cp channels.example.json channels.json`.

## Downloading

`download.py` downloads each configured channel's uploads into a matching folder and saves IDs in `.download-archive.txt` to skip completed videos on later runs. Pass channel URLs to download without storing them in config. `--output-dir` directs media elsewhere; library server scans folders beside `server.py`, so files in another location will not show up unless moved or symlinked (symlinked files are intentionally ignored).

Configure optional proxy with `YTDLP_PROXY` or `--proxy`. Supported URL schemes are `socks5://`, `socks5h://`, `http://`, and `https://`. Avoid credentials in shell history; environment variables are safer. yt-dlp may separately require browser cookies for age-restricted or account-only videos; supply cookies through your local yt-dlp config, never commit cookies.

Run `python3 sync.py` when online to cache channel and playlist metadata. Playlist browsing uses cached order and makes no requests. `yt-dlp` and `curl` are required for sync; `ffmpeg` and `ffprobe` are needed for thumbnails and playback preparation.

## Running the library

`python3 server.py` serves at `http://127.0.0.1:8020`. `python3 server.py --host 0.0.0.0 --port 8020` enables trusted LAN access. No authentication exists; never expose it publicly.

Watch state, metadata, and image thumbnails live in `.youtube-mirror/`, ignored by Git. Prepared playback copies live in `~/.cache/youtube-mirror/playback/`; override cache root with `YOUTUBE_MIRROR_CACHE`.

Run checks with `python3 -m py_compile server.py sync.py download.py check.py` and `python3 check.py`.
