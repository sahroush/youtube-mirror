#!/usr/bin/env python3
"""Serve a local YouTube-style library and refresh metadata with yt-dlp."""

import argparse
import json
import math
import mimetypes
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parent
STATE = ROOT / ".youtube-mirror"
CACHE = STATE / "metadata.json"
USER_STATE = STATE / "user-state.json"
PLAYBACK_CACHE = Path(os.environ.get("YOUTUBE_MIRROR_CACHE", Path.home() / ".cache" / "youtube-mirror")) / "playback"
CHANNELS_FILE = ROOT / "channels.json"
VIDEO_EXTENSIONS = {".mkv", ".mp4", ".webm", ".m4v", ".mov"}
VIDEO_ID = re.compile(r"\[([A-Za-z0-9_-]{11})\]")
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
STATE.mkdir(exist_ok=True)

user_state_lock = threading.Lock()
library_lock = threading.Lock()
library_cache = None
library_cache_time = 0
conversion_locks = {}
conversion_locks_lock = threading.Lock()


def read_json(path, fallback):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return fallback


def user_state():
    state = read_json(USER_STATE, {})
    history = state.get("history", {}) if isinstance(state, dict) else {}
    watch_later = state.get("watchLater", []) if isinstance(state, dict) else []
    valid_history = {}
    if isinstance(history, dict):
        for video_id, entry in history.items():
            if not isinstance(video_id, str) or not SAFE_ID.fullmatch(video_id) or not isinstance(entry, dict):
                continue
            try:
                position, duration = float(entry["position"]), float(entry["duration"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            try:
                updated = float(entry.get("updated", 0))
            except (TypeError, ValueError, OverflowError):
                updated = 0
            if math.isfinite(position) and math.isfinite(duration) and duration > 0:
                valid_history[video_id] = {"position": min(max(position, 0), duration), "duration": duration, "updated": updated if math.isfinite(updated) else 0}
    return {
        "history": valid_history,
        "watchLater": sorted({video_id for video_id in watch_later if isinstance(video_id, str) and SAFE_ID.fullmatch(video_id)}) if isinstance(watch_later, list) else [],
    }

def save_user_state(state):
    temporary = USER_STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    temporary.replace(USER_STATE)

def clean_title(filename):
    title = VIDEO_ID.sub("", Path(filename).stem).strip()
    title = re.sub(r"^\d{8}\s*[-|]\s*", "", title).strip()
    return title or Path(filename).stem


def invalidate_library():
    global library_cache, library_cache_time
    with library_lock:
        library_cache = None
        library_cache_time = 0

def library():
    global library_cache, library_cache_time
    now = time.monotonic()
    with library_lock:
        if library_cache is not None and now - library_cache_time < 2:
            return library_cache
        result = _build_library()
        library_cache = result
        library_cache_time = now
        return result

def _build_library():
    metadata = read_json(CACHE, {})
    channels = read_json(CHANNELS_FILE, {})
    result = []
    for folder in sorted(p for p in ROOT.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith(".") and p.name != "__pycache__"):
        if folder == STATE:
            continue
        channel_meta = metadata.get("channels", {}).get(folder.name, {})
        videos = []
        for path in folder.iterdir():
            if path.is_symlink() or not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
                continue
            match = VIDEO_ID.search(path.name)
            if not match:
                continue
            video_id = match.group(1)
            details = metadata.get("videos", {}).get(video_id, {})
            date = re.match(r"^(\d{4})(\d{2})(\d{2})", path.name)
            videos.append({
                "id": video_id,
                "title": details.get("title") or clean_title(path.name),
                "channel": folder.name,
                "channelTitle": channel_meta.get("title") or folder.name,
                "date": details.get("upload_date") or ("-".join(date.groups()) if date else ""),
                "duration": details.get("duration"),
                "views": details.get("view_count"),
                "file": path.name,
            })
        order = channel_meta.get("uploads", [])
        order_index = {video_id: index for index, video_id in enumerate(order)}
        videos.sort(key=lambda v: (0, order_index[v["id"]]) if v["id"] in order_index else (1, v["date"], v["title"]), reverse=False)
        # Unindexed videos use newest-first order after metadata-ordered uploads.
        indexed = [v for v in videos if v["id"] in order_index]
        unindexed = sorted((v for v in videos if v["id"] not in order_index), key=lambda v: (v["date"], v["title"]), reverse=True)
        videos = indexed + unindexed
        result.append({
            "id": folder.name,
            "title": channel_meta.get("title") or folder.name,
            "thumbnail": channel_meta.get("thumbnail", ""),
            "videos": videos,
            "playlists": channel_meta.get("playlists", []),
            "url": channels.get(folder.name, ""),
        })
    all_videos = [video for channel in result for video in channel["videos"]]
    return {"channels": result, "videos": all_videos}



def image_url(info):
    for key in ("channel_thumbnail", "channel_favicon", "uploader_thumbnail", "avatar", "thumbnail"):
        value = info.get(key)
        if isinstance(value, str) and value.startswith(("https://", "http://")):
            return value
    thumbnails = info.get("thumbnails")
    if isinstance(thumbnails, list):
        for item in reversed(thumbnails):
            if isinstance(item, dict) and isinstance(item.get("url"), str) and item["url"].startswith(("https://", "http://")):
                return item["url"]
    return ""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        print(f"{self.address_string()} {format % args}")

    def send_json(self, value, status=200):
        payload = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        if path == "/api/library":
            return self.send_json(library())
        if path == "/api/state":
            with user_state_lock:
                state = user_state()
                available = {video["id"] for video in library()["videos"]}
                state["history"] = {video_id: entry for video_id, entry in state["history"].items() if video_id in available}
                state["watchLater"] = [video_id for video_id in state["watchLater"] if video_id in available]
                return self.send_json(state)
        if path.startswith("/thumb/"):
            return self.thumbnail(path.removeprefix("/thumb/"))
        if path.startswith("/image/"):
            return self.image(path.removeprefix("/image/"))
        if path == "/api/playlist-order":
            playlist_id = parse_qs(urlsplit(self.path).query).get("id", [""])[0]
            return self.playlist_order(playlist_id)
        if path.startswith("/media/"):
            return self.media(path.removeprefix("/media/"))
        if path == "/" or path == "/index.html":
            target = ROOT / "index.html"
            if target.is_file():
                data = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                return self.wfile.write(data)
            return self.send_error(404)
        return self.send_error(404)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path in {"/api/history/progress", "/api/history/remove", "/api/watch-later"}:
            length = self.headers.get("Content-Length", "")
            if not length.isdigit() or int(length) > 8192:
                return self.send_error(400, "Invalid request size")
            try:
                body = json.loads(self.rfile.read(int(length)))
            except (json.JSONDecodeError, UnicodeDecodeError):
                return self.send_error(400, "Invalid JSON body")
            if not isinstance(body, dict) or not isinstance(body.get("id"), str) or not SAFE_ID.fullmatch(body["id"]):
                return self.send_error(400, "Invalid video ID")
            video_id = body["id"]
            if not self.find_video(video_id):
                return self.send_error(404, "Video not found")
            with user_state_lock:
                state = user_state()
                if path == "/api/history/progress":
                    try:
                        if isinstance(body.get("position"), bool) or isinstance(body.get("duration"), bool):
                            raise ValueError("Boolean is not a position or duration")
                        position, duration = float(body["position"]), float(body["duration"])
                    except (KeyError, TypeError, ValueError, OverflowError):
                        return self.send_error(400, "Invalid playback progress")
                    if not math.isfinite(position) or not math.isfinite(duration) or duration <= 0:
                        return self.send_error(400, "Invalid playback progress")
                    try:
                        updated = float(body["updated"])
                    except (KeyError, TypeError, ValueError, OverflowError):
                        updated = time.time()
                    if not math.isfinite(updated):
                        updated = time.time()
                    previous = state["history"].get(video_id)
                    if not previous or updated >= previous["updated"]:
                        state["history"][video_id] = {
                            "position": min(max(position, 0), duration),
                            "duration": duration,
                            "updated": updated,
                        }
                elif path == "/api/history/remove":
                    state["history"].pop(video_id, None)
                else:
                    saved = body.get("saved")
                    if not isinstance(saved, bool):
                        return self.send_error(400, "Invalid Watch later state")
                    watch_later = set(state["watchLater"])
                    if saved:
                        watch_later.add(video_id)
                    else:
                        watch_later.discard(video_id)
                    state["watchLater"] = sorted(watch_later)
                try:
                    save_user_state(state)
                except OSError as exc:
                    return self.send_error(500, f"Could not save watch data: {exc}")
                return self.send_json(state)
        return self.send_error(404)

    def find_video(self, video_id):
        if not SAFE_ID.fullmatch(video_id):
            return None
        data = library()
        video = next((v for v in data["videos"] if v["id"] == video_id), None)
        if not video:
            return None
        path = (ROOT / video["channel"] / video["file"]).resolve()
        if path.parent != (ROOT / video["channel"]).resolve() or not path.is_file():
            return None
        return path

    def prepare_video(self, source, video_id):
        try:
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name", "-of", "default=nw=1:nk=1", str(source)],
                capture_output=True, text=True, timeout=30, check=False,
            )
        except subprocess.TimeoutExpired:
            self.send_error(504, "Video probe timed out")
            return None
        codec = probe.stdout.strip() if probe.returncode == 0 else ""
        webm = codec in {"av1", "vp9"}
        suffix = ".webm" if webm else ".mp4"
        playable = PLAYBACK_CACHE / f"{video_id}{suffix}"
        temporary = playable.with_name(f"{video_id}.{threading.get_ident()}.tmp{suffix}")
        command = ["ffmpeg", "-v", "error", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?"]
        if webm:
            command += ["-c", "copy", "-f", "webm"]
        elif codec == "h264":
            command += ["-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart"]
        else:
            command += ["-vf", "scale=w='min(1920,iw)':h='min(1080,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart"]
        try:
            result = subprocess.run(command + ["-y", str(temporary)], capture_output=True, timeout=3600, check=False)
            if result.returncode or not temporary.is_file():
                self.send_error(415, "Could not prepare this video for browser playback")
                return None
            temporary.replace(playable)
            return playable
        except subprocess.TimeoutExpired:
            self.send_error(504, "Video preparation timed out")
            return None
        finally:
            temporary.unlink(missing_ok=True)

    def stream_prepared(self, source, video_id):
        try:
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name", "-of", "default=nw=1:nk=1", str(source)],
                capture_output=True, text=True, timeout=30, check=False,
            )
        except subprocess.TimeoutExpired:
            return self.send_error(504, "Video probe timed out")
        codec = probe.stdout.strip() if probe.returncode == 0 else ""
        webm = codec in {"av1", "vp9"}
        suffix = ".webm" if webm else ".mp4"
        playable = PLAYBACK_CACHE / f"{video_id}{suffix}"
        temporary = playable.with_name(f"{video_id}.{threading.get_ident()}.tmp{suffix}")
        command = ["ffmpeg", "-v", "error", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?"]
        if webm:
            command += ["-c", "copy", "-f", "webm", "pipe:1"]
        elif codec == "h264":
            command += ["-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
        else:
            command += ["-vf", "scale=w='min(1920,iw)':h='min(1080,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError as exc:
            return self.send_error(415, f"Could not start video preparation: {exc}")
        self.send_response(200)
        self.send_header("Content-Type", "video/webm" if webm else "video/mp4")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        connected = True
        try:
            with temporary.open("wb") as output:
                assert process.stdout is not None
                while chunk := process.stdout.read(256 * 1024):
                    output.write(chunk)
                    if connected:
                        try:
                            self.wfile.write(chunk)
                            self.wfile.flush()
                        except OSError:
                            connected = False
            if process.wait(timeout=3600) == 0 and temporary.stat().st_size:
                temporary.replace(playable)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait()
        finally:
            temporary.unlink(missing_ok=True)
            if process.stdout:
                process.stdout.close()

    def image(self, image_id):
        if not re.fullmatch(r"[a-f0-9]{64}", image_id):
            return self.send_error(404)
        directory = STATE / "images"
        for suffix, content_type in ((".jpg", "image/jpeg"), (".png", "image/png"), (".webp", "image/webp"), (".gif", "image/gif")):
            path = directory / f"{image_id}{suffix}"
            if path.is_file() and not path.is_symlink():
                data = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                return self.wfile.write(data)
        return self.send_error(404)

    def playlist_order(self, playlist_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", playlist_id):
            return self.send_json({"error": "Invalid playlist ID"}, 400)
        metadata = read_json(CACHE, {})
        for channel in metadata.get("channels", {}).values():
            for playlist in channel.get("playlists", []):
                if playlist.get("id") != playlist_id:
                    continue
                if not playlist.get("order_loaded", bool(playlist.get("videos"))):
                    return self.send_json({"error": "Playlist order is not cached. Run python3 sync.py while online, then try again."}, 409)
                return self.send_json({"videos": playlist.get("videos", []), "thumbnail": playlist.get("thumbnail", "")})
        return self.send_json({"error": "Playlist not found"}, 404)

    def thumbnail(self, video_id):
        path = self.find_video(video_id)
        if not path:
            return self.send_error(404)
        output = STATE / "thumbnails" / f"{video_id}.jpg"
        output.parent.mkdir(exist_ok=True)
        if not output.exists():
            result = subprocess.run(
                ["ffmpeg", "-v", "error", "-ss", "00:00:05", "-i", str(path), "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "5", "-y", str(output)],
                capture_output=True, timeout=45, check=False,
            )
            if result.returncode or not output.is_file():
                return self.send_error(404)
        data = output.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def media(self, video_id):
        path = self.find_video(video_id)
        if not path:
            return self.send_error(404)
        if path.suffix.lower() != ".mp4":
            PLAYBACK_CACHE.mkdir(parents=True, exist_ok=True)
            with conversion_locks_lock:
                lock = conversion_locks.setdefault(video_id, threading.Lock())
            with lock:
                cached = next((candidate for suffix in (".mp4", ".webm") if (candidate := PLAYBACK_CACHE / f"{video_id}{suffix}").is_file() and candidate.stat().st_mtime_ns >= path.stat().st_mtime_ns), None)
                if cached:
                    path = cached
                elif self.headers.get("Range") and not re.match(r"bytes=0-", self.headers["Range"].strip()):
                    path = self.prepare_video(path, video_id)
                    if not path:
                        return
                else:
                    return self.stream_prepared(path, video_id)
        size = path.stat().st_size
        start, end = 0, size - 1
        range_header = self.headers.get("Range")
        if range_header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
            if not match or not any(match.groups()):
                return self.send_error(416)
            left, right = match.groups()
            if left:
                start = int(left)
                end = min(int(right), size - 1) if right else size - 1
            else:
                length = int(right)
                start = max(0, size - length)
            if start >= size or end < start:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        length = end - start + 1
        self.send_response(206 if range_header else 200)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if range_header:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with path.open("rb") as source:
            source.seek(start)
            remaining = length
            while remaining:
                chunk = source.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)


def main():
    parser = argparse.ArgumentParser(description="Serve your local video library")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address; use 0.0.0.0 for trusted LAN access")
    parser.add_argument("--port", type=int, default=8020)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Offline library: http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopping server")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
