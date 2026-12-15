"""Process and executable helpers shared by media and download services."""
from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable


def find_tool(name: str) -> str | None:
    """Return the executable path when a command exists in PATH."""
    return shutil.which(name)


def find_ytdlp_command() -> list[str] | None:
    """Prefer the installed Python package, then fall back to the standalone CLI."""
    if importlib.util.find_spec("yt_dlp") is not None:
        return [sys.executable, "-m", "yt_dlp"]
    executable = shutil.which("yt-dlp")
    return [executable] if executable else None


def find_youtube_js_runtime() -> str | None:
    """Return a supported yt-dlp JavaScript runtime name when installed."""
    minimum_versions = {"deno": (2, 3, 0), "node": (22, 0, 0)}
    for name, minimum in minimum_versions.items():
        executable = shutil.which(name)
        if not executable:
            continue
        try:
            result = run_command([executable, "--version"])
        except OSError:
            continue
        match = re.search(r"(?:v)?(\d+)\.(\d+)\.(\d+)", result.stdout or result.stderr)
        if result.returncode != 0 or not match:
            continue
        version = tuple(int(part) for part in match.groups())
        if version >= minimum:
            return name
    return None


def run_command(command: Iterable[str]) -> subprocess.CompletedProcess[str]:
    """Run a command without opening a console window on Windows."""
    startupinfo = None
    if hasattr(subprocess, "STARTUPINFO"):
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return subprocess.run(
        list(command), text=True, capture_output=True, check=False, startupinfo=startupinfo
    )
