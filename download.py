#!/usr/bin/env python3
"""Download channel videos into folders scanned by the local library."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit


def main():
    parser = argparse.ArgumentParser(description="Download YouTube channels with yt-dlp")
    parser.add_argument("channels", nargs="*", help="Channel URLs; defaults to URLs in channels.json")
    parser.add_argument("--channels-file", type=Path, default=Path(__file__).with_name("channels.json"))
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent,
                        help="Folder where yt-dlp creates one folder per channel")
    parser.add_argument("--proxy", default=os.environ.get("YTDLP_PROXY"),
                        help="Proxy URL; defaults to YTDLP_PROXY or no proxy")
    parser.add_argument("--archive", type=Path, default=Path(__file__).with_name(".download-archive.txt"),
                        help="yt-dlp download archive path")
    args = parser.parse_args()
    if args.proxy:
        proxy = urlsplit(args.proxy)
        if proxy.scheme not in {"socks5", "socks5h", "http", "https"} or not proxy.hostname:
            parser.error("--proxy must be a socks5://, socks5h://, http://, or https:// URL")

    try:
        configured = json.loads(args.channels_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        configured = {}
    except (OSError, json.JSONDecodeError) as exc:
        parser.error(f"cannot read channels file: {exc}")
    if not isinstance(configured, dict) or not all(isinstance(name, str) and isinstance(url, str) for name, url in configured.items()):
        parser.error("channels file must contain a JSON object of folder names to URLs")
    urls = args.channels or list(configured.values())
    if not urls:
        parser.error("pass channel URLs or add them to channels.json")

    downloads = []
    for url in urls:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in {"http", "https"} or not (host == "youtube.com" or host.endswith(".youtube.com")):
            parser.error(f"expected a YouTube channel URL: {url}")
        segments = [segment for segment in parsed.path.split("/") if segment]
        handle = next((segment for segment in segments if segment.startswith("@")), segments[0] if segments else "")
        folder = re.sub(r"[^\w.-]", "-", handle.lstrip("@"), flags=re.UNICODE).strip(".-")
        if not folder or folder in {".", ".."}:
            parser.error(f"cannot derive a safe folder name from URL: {url}")
        if url in configured.values():
            folder = next(name for name, configured_url in configured.items() if configured_url == url)
        else:
            configured[folder] = url
        downloads.append((url, folder))
    if args.channels or not args.channels_file.exists():
        args.channels_file.write_text(json.dumps(configured, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    args.archive.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "yt-dlp", "--yes-playlist", "--download-archive", str(args.archive),
        "--merge-output-format", "mkv",
    ]
    if args.proxy:
        command += ["--proxy", args.proxy]
    failures = 0
    for url, folder in downloads:
        print(f"Downloading {url}", flush=True)
        result = subprocess.run(command + ["--output", str(args.output_dir / folder / "%(upload_date)s - %(title)s [%(id)s].%(ext)s"), url], check=False)
        if result.returncode:
            failures += 1
            print(f"yt-dlp failed ({result.returncode}): {url}", file=sys.stderr)
    if failures:
        print(f"Failed channels: {failures}/{len(urls)}", file=sys.stderr)
        return 1
    print(f"Download complete: {len(downloads)} channel(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
