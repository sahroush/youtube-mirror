#!/usr/bin/env python3
"""Manually sync YouTube metadata and playlist order for offline browsing."""

import argparse
import hashlib
import json
import mimetypes
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import server


def fetch_json(url, proxy):
    command = ["yt-dlp"]
    if proxy:
        command += ["--proxy", proxy]
    proc = subprocess.run(
        command + ["--ignore-errors", "--flat-playlist", "--dump-single-json", "--no-warnings", url],
        capture_output=True, text=True, timeout=180, check=False,
    )
    if proc.returncode and not proc.stdout.strip():
        raise RuntimeError((proc.stderr.strip().splitlines() or ["yt-dlp failed"])[-1])
    return json.loads(proc.stdout)


def image_url(info, channel=False):
    keys = ("channel_thumbnail", "channel_favicon", "uploader_thumbnail", "avatar") if channel else ("thumbnail",)
    for key in keys:
        value = info.get(key)
        if isinstance(value, str) and value.startswith(("https://", "http://")):
            return value
    for item in reversed(info.get("thumbnails") or []):
        value = item.get("url") if isinstance(item, dict) else None
        if isinstance(value, str) and value.startswith(("https://", "http://")):
            return value
    return ""


def cache_image(url, proxy):
    if not url:
        return ""
    host = (urlsplit(url).hostname or "").lower()
    if not url.startswith("https://") or not any(host == domain or host.endswith("." + domain) for domain in ("youtube.com", "ytimg.com", "googleusercontent.com", "ggpht.com")):
        return ""
    command = ["curl", "--fail", "--silent", "--show-error", "--location", "--max-time", "15", "--max-filesize", str(5 * 1024 * 1024)]
    if proxy:
        proxy_url = urlsplit(proxy)
        if proxy_url.scheme not in {"socks5", "socks5h", "http", "https"} or not proxy_url.hostname:
            return ""
        if proxy_url.scheme in {"socks5", "socks5h"}:
            command += ["--socks5-hostname", f"{proxy_url.hostname}:{proxy_url.port or 1080}"]
        else:
            command += ["--proxy", proxy]
    result = subprocess.run(
        command + ["--write-out", "\n%{content_type}\n%{url_effective}", url],
        capture_output=True, timeout=20, check=False,
    )
    if result.returncode:
        return ""
    data, content_type, final_url = result.stdout.rsplit(b"\n", 2)
    content_type = content_type.decode("ascii", "ignore").split(";", 1)[0].lower()
    host = (urlsplit(final_url.decode("utf-8", "ignore")).hostname or "").lower()
    if not any(host == domain or host.endswith("." + domain) for domain in ("youtube.com", "ytimg.com", "googleusercontent.com", "ggpht.com")) or content_type not in {"image/jpeg", "image/png", "image/webp", "image/gif"} or not data:
        return ""
    extension = mimetypes.guess_extension(content_type)
    if not extension:
        return ""
    image_id = hashlib.sha256(url.encode()).hexdigest()
    directory = server.STATE / "images"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{image_id}{extension}"
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(target)
    return f"/image/{image_id}"


def progress(label, current, total):
    width = 24
    filled = round(width * current / total) if total else width
    bar = "#" * filled + "-" * (width - filled)
    print(f"\r{label} [{bar}] {current}/{total}", end="\n" if current == total else "", flush=True)


def save(metadata):
    temporary = server.CACHE.with_suffix(".tmp")
    temporary.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    temporary.replace(server.CACHE)
    server.invalidate_library()


def main():
    parser = argparse.ArgumentParser(description="Cache metadata for downloaded YouTube channels")
    parser.add_argument("--proxy", default=os.environ.get("YTDLP_PROXY"), help="Proxy URL; defaults to YTDLP_PROXY or no proxy")
    args = parser.parse_args()
    if args.proxy:
        parsed_proxy = urlsplit(args.proxy)
        if parsed_proxy.scheme not in {"socks5", "socks5h", "http", "https"} or not parsed_proxy.hostname:
            parser.error("--proxy must be a socks5://, socks5h://, http://, or https:// URL")
    proxy = args.proxy
    configured = server.read_json(server.CHANNELS_FILE, {})
    metadata = server.read_json(server.CACHE, {})
    metadata.setdefault("channels", {})
    metadata.setdefault("videos", {})
    folders = sorted(
        path for path in server.ROOT.iterdir()
        if path.is_dir() and not path.is_symlink() and not path.name.startswith(".") and path.name != "__pycache__"
    )
    errors = []

    for index, folder in enumerate(folders, 1):
        progress("Channels", index, len(folders))
        base = (configured.get(folder.name) or ("https://www.youtube.com/@h0ser" if folder.name == "hoser" else f"https://www.youtube.com/@{folder.name}")).rstrip("/")
        old_channel = metadata["channels"].get(folder.name, {})
        try:
            try:
                uploads = fetch_json(base + "/videos", proxy)
            except (RuntimeError, json.JSONDecodeError, OSError, subprocess.TimeoutExpired):
                uploads = None
            if not uploads or not uploads.get("entries"):
                uploads = fetch_json(base, proxy)
            if not uploads:
                raise RuntimeError("No channel metadata returned")
            details = fetch_json(base, proxy)
            title = uploads.get("channel") or uploads.get("uploader") or old_channel.get("title") or folder.name
            avatar = image_url(uploads, channel=True) or image_url(details, channel=True)
            thumbnail = cache_image(avatar, proxy) or old_channel.get("thumbnail", "")
            entries = [entry for entry in uploads.get("entries", []) if entry and entry.get("id")]
            if not thumbnail and entries:
                thumbnail = cache_image(image_url(entries[0], channel=True), proxy) or thumbnail
            channel = {**old_channel, "title": title, "thumbnail": thumbnail, "uploads": [entry["id"] for entry in entries]}
            channel.setdefault("playlists", [])
            metadata["channels"][folder.name] = channel
            for entry in entries:
                metadata["videos"][entry["id"]] = {
                    **metadata["videos"].get(entry["id"], {}),
                    "title": entry.get("title"),
                    "duration": entry.get("duration"),
                    "view_count": entry.get("view_count"),
                    "upload_date": entry.get("upload_date"),
                }
            try:
                playlists = fetch_json(base + "/playlists", proxy)
            except (RuntimeError, json.JSONDecodeError, OSError, subprocess.TimeoutExpired):
                playlists = None
            if playlists is not None:
                old_by_id = {item.get("id"): item for item in channel["playlists"]}
                channel["playlists"] = []
                for entry in (playlists.get("entries") or []):
                    if not entry or not entry.get("id"):
                        continue
                    old = old_by_id.get(entry["id"], {})
                    playlist_url = entry.get("url") or f"https://www.youtube.com/playlist?list={entry['id']}"
                    image = cache_image(image_url(entry), proxy) or old.get("thumbnail", "")
                    channel["playlists"].append({
                        **old,
                        "id": entry["id"],
                        "title": entry.get("title") or old.get("title") or "Untitled playlist",
                        "thumbnail": image,
                        "count": entry.get("playlist_count"),
                        "videos": old.get("videos", []),
                        "order_loaded": old.get("order_loaded", bool(old.get("videos"))),
                        "url": playlist_url,
                    })
            save(metadata)
        except Exception as exc:
            errors.append(f"{folder.name}: {exc}")
            print(f"\n{folder.name}: {exc}", file=sys.stderr)
            if folder.name not in metadata["channels"]:
                metadata["channels"][folder.name] = {"title": folder.name, "thumbnail": "", "uploads": [], "playlists": []}
            save(metadata)

    playlists = [
        (channel_name, playlist)
        for channel_name, channel in metadata["channels"].items()
        for playlist in channel.get("playlists", [])
        if not playlist.get("order_loaded", bool(playlist.get("videos")))
    ]
    local_ids = {video["id"] for video in server.library()["videos"]}
    for index, (channel_name, playlist) in enumerate(playlists, 1):
        progress("Playlist order", index, len(playlists))
        try:
            detail = fetch_json(playlist.get("url") or f"https://www.youtube.com/playlist?list={playlist['id']}", proxy)
            if not detail or not isinstance(detail.get("entries"), list):
                raise RuntimeError("No playlist entries returned")
            playlist["videos"] = [entry["id"] for entry in detail["entries"] if entry and entry.get("id")]
            playlist["order_loaded"] = True
            if not playlist.get("thumbnail"):
                playlist["thumbnail"] = cache_image(image_url(detail), proxy)
            if not playlist.get("thumbnail"):
                local_id = next((video_id for video_id in playlist["videos"] if video_id in local_ids), None)
                if local_id:
                    playlist["thumbnail"] = f"/thumb/{local_id}"
            playlist.pop("error", None)
            save(metadata)
        except Exception as exc:
            playlist["error"] = str(exc)
            errors.append(f"{channel_name}/{playlist.get('title', playlist['id'])}: {exc}")
            print(f"\n{channel_name}/{playlist.get('title', playlist['id'])}: {exc}", file=sys.stderr)
            save(metadata)

    total = sum(len(channel.get("playlists", [])) for channel in metadata["channels"].values())
    cached = sum(
        bool(playlist.get("order_loaded", bool(playlist.get("videos"))))
        for channel in metadata["channels"].values()
        for playlist in channel.get("playlists", [])
    )
    print(f"\nOffline metadata ready: {len(folders)} channels, {cached}/{total} playlist orders cached, {len(metadata['videos'])} videos indexed.")
    if errors:
        print(f"Sync had {len(errors)} error(s); failed entries remain available for next run.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
