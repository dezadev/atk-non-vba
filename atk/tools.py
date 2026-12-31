"""Process and executable helpers shared by media and download services."""
from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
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


def run_command(command: Iterable[str], timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    """Run a command without opening a console window on Windows."""
    startupinfo = None
    if hasattr(subprocess, "STARTUPINFO"):
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return subprocess.run(
        list(command), text=True, capture_output=True, check=False, startupinfo=startupinfo, timeout=timeout
    )



def ensure_recent_ytdlp() -> str:
    """Update yt-dlp to its nightly build when the installed release is stale."""
    command = find_ytdlp_command()
    if not command:
        raise RuntimeError("yt-dlp belum terpasang. Pasang yt-dlp lalu coba lagi.")

    def read_version() -> tuple[str, datetime]:
        result = run_command([*command, "--version"])
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "tidak ada detail").strip()
            raise RuntimeError(f"Gagal membaca versi yt-dlp: {detail}")
        version = (result.stdout or result.stderr).strip().splitlines()[0]
        match = re.search(r"(20\d{2})\.(\d{2})\.(\d{2})", version)
        if not match:
            raise RuntimeError(f"Format versi yt-dlp tidak dikenali: {version}")
        try:
            release_date = datetime.strptime(".".join(match.groups()), "%Y.%m.%d")
        except ValueError as exc:
            raise RuntimeError(f"Tanggal versi yt-dlp tidak valid: {version}") from exc
        return version, release_date

    version, release_date = read_version()
    if datetime.now() - release_date <= timedelta(days=90):
        return version

    if len(command) > 1 and command[-2:] == ["-m", "yt_dlp"]:
        update_command = [
            command[0],
            "-m",
            "pip",
            "install",
            "--upgrade",
            "--pre",
            "yt-dlp[default]",
        ]
    else:
        update_command = [*command, "--update-to", "nightly"]

    update_result = run_command(update_command, timeout=300)
    if update_result.returncode != 0:
        detail = (update_result.stderr or update_result.stdout or "tidak ada detail").strip()
        raise RuntimeError(f"Gagal memperbarui yt-dlp: {detail[-1200:]}")

    updated_version, updated_date = read_version()
    if datetime.now() - updated_date > timedelta(days=90):
        raise RuntimeError(
            f"yt-dlp masih terlalu lama setelah pembaruan ({updated_version}). "
            "Periksa koneksi internet dan izin instalasi paket."
        )
    return updated_version
