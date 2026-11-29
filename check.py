#!/usr/bin/env python3
"""Small assert-based checks for downloader URL handling and proxy validation."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import download


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        config = root / "channels.json"
        config.write_text(json.dumps({"custom-folder": "https://www.youtube.com/@Example"}), encoding="utf-8")
        output = root / "media"
        archive = root / "archive.txt"
        calls = []

        def fake_run(command, check=False):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)

        with patch.object(sys, "argv", ["download.py", "--channels-file", str(config), "--output-dir", str(output), "--archive", str(archive)]), patch.object(download.subprocess, "run", fake_run):
            assert download.main() == 0

        assert len(calls) == 1
        assert str(output / "custom-folder" / "%(upload_date)s - %(title)s [%(id)s].%(ext)s") in calls[0]
        assert "--download-archive" in calls[0]
        assert json.loads(config.read_text(encoding="utf-8"))["custom-folder"] == "https://www.youtube.com/@Example"

        with patch.object(sys, "argv", ["download.py", "--channels-file", str(config), "--proxy", "file:///etc/passwd"]):
            try:
                download.main()
            except SystemExit as error:
                assert error.code == 2
            else:
                raise AssertionError("Invalid proxy scheme must be rejected")

        with patch.object(sys, "argv", ["download.py", "--channels-file", str(config), "https://example.com/@bad"]):
            try:
                download.main()
            except SystemExit as error:
                assert error.code == 2
            else:
                raise AssertionError("Non-YouTube URL must be rejected")

    print("OK: channel downloads build safe output paths; invalid proxy and URL rejected")

if __name__ == "__main__":
    main()
