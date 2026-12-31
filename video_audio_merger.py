#!/usr/bin/env python3
"""A desktop app to merge media with FFmpeg and download YouTube playlists.

Targeted for Python 3.14+ and uses only the standard library plus installed
``ffmpeg`` and optional ``yt-dlp`` executables. The UI is intentionally compact
and Indonesian-language for easy local use.
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import queue
import re
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tkinter import END, EXTENDED, BooleanVar, DoubleVar, IntVar, Listbox, StringVar, Tk, filedialog, messagebox, ttk
from typing import Any, Iterable, Sequence
from urllib.parse import urlparse

APP_TITLE = "Toolkit Video & Audio (FFmpeg + yt-dlp)"
VIDEO_EXTENSIONS = (("Video", "*.mp4 *.mkv *.mov *.avi *.webm *.m4v"), ("Semua file", "*.*"))
AUDIO_EXTENSIONS = (("Audio", "*.mp3 *.wav *.aac *.m4a *.ogg *.flac"), ("Semua file", "*.*"))
OUTPUT_EXTENSIONS = (("MP4", "*.mp4"), ("MKV", "*.mkv"), ("Semua file", "*.*"))


def application_directory() -> Path:
    """Return the directory containing the script or packaged application."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def error_log_backup_directory() -> Path:
    """Return the logs folder next to the script or packaged application."""
    return application_directory() / "logs"


def backup_error_log(log_lines: Sequence[str], directory: Path | None = None) -> Path:
    """Write the complete application log to a unique UTF-8 error file."""
    backup_dir = directory or error_log_backup_directory()
    backup_dir.mkdir(parents=True, exist_ok=True)
    created_at = datetime.now().astimezone()
    path = backup_dir / f"error-{created_at.strftime('%Y%m%d-%H%M%S-%f')}.log"
    lines = list(log_lines)
    if not lines:
        lines = ["(log kosong)"]
    contents = f"Backup error aplikasi - {created_at.isoformat()}\n\n" + "\n".join(lines) + "\n"
    temp_path = path.with_suffix(".log.tmp")
    try:
        temp_path.write_text(contents, encoding="utf-8")
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)
    return path


# Compatibility re-exports keep existing callers and the legacy Tk UI working.
from atk.downloads.youtube import (
    build_youtube_android_fallback_command,
    build_youtube_item_command,
    build_youtube_playlist_command,
    build_youtube_playlist_probe_command,
    parse_youtube_playlist_items,
)
from atk.media.ffmpeg import (
    build_looped_input_args,
    display_media_name,
    find_tool,
    format_duration,
    media_input_args,
    probe_duration,
    run_command,
    total_duration,
    write_concat_list,
)
from atk.media.pairing import (
    build_pair_ffmpeg_command,
    expected_pair_duration,
    pair_output_paths,
)
from atk.models import DownloadItem, MediaInfo, MediaPair, PairMergeJob


from atk.tools import ensure_recent_ytdlp, find_ytdlp_command, find_youtube_js_runtime
from atk.credentials import (
    delete_openai_api_key as delete_saved_openai_api_key,
    delete_gemini_api_key as delete_saved_gemini_api_key,
    load_gemini_api_key,
    load_openai_api_key,
    save_gemini_api_key as store_gemini_api_key,
    save_openai_api_key as store_openai_api_key,
)
from atk.shorts import (
    GeminiShortsService,
    OpenAIShortsService,
    cleanup_work_directory,
    export_short_clips,
    validate_youtube_url,
)
from atk.web.assets import load_asset


# Keep names available for integrations while serving maintained static files.
WEB_INDEX_HTML = load_asset("index.html")
WEB_APP_JS = load_asset("app.js")



class MergerApp:
    """Tkinter UI for merging media and downloading YouTube playlists."""

    def __init__(self, root: Tk) -> None:
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("900x680")
        self.root.minsize(760, 560)
        self._configure_styles()

        self.video_files: list[Path] = []
        self.audio_files: list[Path] = []
        self.video_path = StringVar()
        self.audio_path = StringVar()
        self.output_path = StringVar()
        self.video_list: Listbox | None = None
        self.audio_list: Listbox | None = None
        self.download_queue_list: Listbox | None = None
        self.downloaded_list: Listbox | None = None
        self.download_queue_items: list[DownloadItem] = []
        self.downloaded_items: list[DownloadItem] = []
        self.playlist_url = StringVar()
        self.download_dir = StringVar(value=str(Path.home() / "Downloads"))
        self.download_format = StringVar(value="video")
        self.duration_mode = StringVar(value="shortest")
        self.video_volume = IntVar(value=0)
        self.audio_volume = IntVar(value=100)
        self.overwrite = BooleanVar(value=True)
        self.status = StringVar(value="Pilih file video dan audio untuk mulai.")
        self.progress = DoubleVar(value=0)
        self.log_queue: queue.Queue[str] = queue.Queue()

        self._build_ui()
        self._poll_log_queue()
        self._check_tools()

    def _configure_styles(self) -> None:
        """Apply a calmer, more polished ttk theme."""
        self.root.configure(bg="#eef2f7")
        self.root.option_add("*Font", ("Segoe UI", 10))
        self.root.option_add("*Listbox.Font", ("Segoe UI", 10))
        self.root.option_add("*Listbox.Background", "#ffffff")
        self.root.option_add("*Listbox.Foreground", "#111827")
        self.root.option_add("*Listbox.SelectBackground", "#2563eb")
        self.root.option_add("*Listbox.SelectForeground", "#ffffff")

        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        colors = {
            "bg": "#eef2f7",
            "surface": "#ffffff",
            "surface_alt": "#f8fafc",
            "border": "#d8dee9",
            "text": "#111827",
            "muted": "#64748b",
            "primary": "#2563eb",
            "primary_hover": "#1d4ed8",
        }
        style.configure(".", background=colors["bg"], foreground=colors["text"], font=("Segoe UI", 10))
        style.configure("TFrame", background=colors["bg"])
        style.configure("Card.TFrame", background=colors["surface"], relief="flat")
        style.configure("Hero.TFrame", background="#1e3a8a", relief="flat")
        style.configure("TLabel", background=colors["bg"], foreground=colors["text"])
        style.configure("Card.TLabel", background=colors["surface"], foreground=colors["text"])
        style.configure("HeroTitle.TLabel", background="#1e3a8a", foreground="#ffffff", font=("Segoe UI", 18, "bold"))
        style.configure("HeroSubtitle.TLabel", background="#1e3a8a", foreground="#dbeafe", font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=colors["surface"], foreground=colors["muted"])
        style.configure("TLabelframe", background=colors["surface"], bordercolor=colors["border"], relief="solid")
        style.configure("TLabelframe.Label", background=colors["surface"], foreground=colors["text"], font=("Segoe UI", 10, "bold"))
        style.configure("TNotebook", background=colors["bg"], borderwidth=0)
        style.configure("TNotebook.Tab", padding=(16, 8), font=("Segoe UI", 10, "bold"))
        style.map("TNotebook.Tab", background=[("selected", colors["surface"]), ("active", colors["surface_alt"])])
        style.configure("TButton", padding=(12, 7), font=("Segoe UI", 10, "bold"), borderwidth=1)
        style.configure("Accent.TButton", background=colors["primary"], foreground="#ffffff")
        style.map("Accent.TButton", background=[("active", colors["primary_hover"]), ("pressed", "#1e40af")])
        style.configure("TEntry", fieldbackground="#ffffff", bordercolor=colors["border"], padding=6)
        style.configure("Horizontal.TProgressbar", background=colors["primary"], troughcolor="#dbeafe", bordercolor="#dbeafe")
        style.configure("Treeview", background="#ffffff", fieldbackground="#ffffff", foreground=colors["text"], rowheight=24, bordercolor=colors["border"])
        style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"), background=colors["surface_alt"])

    def _build_ui(self) -> None:
        self.root.rowconfigure(0, weight=3)
        self.root.rowconfigure(1, weight=2)
        self.root.columnconfigure(0, weight=1)

        main_pane = ttk.PanedWindow(self.root, orient="vertical")
        main_pane.grid(row=0, column=0, rowspan=2, sticky="nsew")

        notebook = ttk.Notebook(main_pane)
        status_frame = ttk.Frame(main_pane, padding=(12, 8, 12, 12))
        main_pane.add(notebook, weight=4)
        main_pane.add(status_frame, weight=1)

        merge_tab = ttk.Frame(notebook, padding=18)
        download_tab = ttk.Frame(notebook, padding=18)
        notebook.add(merge_tab, text="Gabung Media")
        notebook.add(download_tab, text="Download YouTube")

        self._build_merge_tab(merge_tab)
        self._build_download_tab(download_tab)
        self._build_progress_and_log(status_frame, start_row=0)

    def _build_merge_tab(self, main: ttk.Frame) -> None:
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(2, weight=1)

        self._section_header(
            main,
            "Penggabung Video & Audio",
            "Kelola daftar video/audio, acak urutan bila perlu, lalu gabungkan dengan kontrol durasi yang jelas.",
        )

        self.video_list = self._media_list_panel(
            main, 2, 0, "Daftar Video", self._add_video_files, self._remove_selected_videos, self._shuffle_videos
        )
        self.audio_list = self._media_list_panel(
            main, 2, 1, "Daftar Audio", self._add_audio_files, self._remove_selected_audios, self._shuffle_audios
        )

        output_row = ttk.Frame(main)
        output_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 4))
        output_row.columnconfigure(1, weight=1)
        self._file_row(output_row, 0, "Output", self.output_path, self._choose_output)

        options = ttk.LabelFrame(main, text="Penyesuaian durasi", padding=10)
        options.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 6))
        for value, text in (
            ("shortest", "Selesai di durasi terpendek (audio/video dipotong otomatis)"),
            ("video", "Ikuti durasi video (audio dipotong atau diulang sampai cukup)"),
            ("audio", "Ikuti durasi audio (video di-loop bila audio lebih panjang)"),
        ):
            ttk.Radiobutton(options, text=text, variable=self.duration_mode, value=value).pack(anchor="w", pady=2)

        mix = ttk.LabelFrame(main, text="Volume", padding=10)
        mix.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(6, 8))
        mix.columnconfigure(1, weight=1)
        ttk.Label(mix, text="Audio asli video").grid(row=0, column=0, sticky="w")
        ttk.Scale(mix, from_=0, to=100, variable=self.video_volume).grid(row=0, column=1, sticky="ew", padx=10)
        ttk.Label(mix, textvariable=self.video_volume).grid(row=0, column=2)
        ttk.Label(mix, text="Audio baru").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Scale(mix, from_=0, to=150, variable=self.audio_volume).grid(row=1, column=1, sticky="ew", padx=10, pady=(8, 0))
        ttk.Label(mix, textvariable=self.audio_volume).grid(row=1, column=2, pady=(8, 0))
        ttk.Checkbutton(mix, text="Timpa file output jika sudah ada", variable=self.overwrite).grid(row=2, column=0, columnspan=3, sticky="w", pady=(10, 0))

        buttons = ttk.Frame(main)
        buttons.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        ttk.Button(buttons, text="Gabungkan Sekarang", style="Accent.TButton", command=self._start_merge).pack(side="left")
        ttk.Button(buttons, text="Acak Semua", command=self._shuffle_all_media).pack(side="left", padx=8)
        ttk.Button(buttons, text="Keluar", command=self.root.destroy).pack(side="right")

    def _build_download_tab(self, main: ttk.Frame) -> None:
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(5, weight=1)

        self._section_header(
            main,
            "YouTube Playlist Downloader",
            "Tambahkan URL ke antrian, lalu download sebagai video MP4 terbaik atau audio MP3 berkualitas tinggi.",
        )

        url_row = ttk.Frame(main)
        url_row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=4)
        url_row.columnconfigure(1, weight=1)
        ttk.Label(url_row, text="URL Playlist").grid(row=0, column=0, sticky="w")
        ttk.Entry(url_row, textvariable=self.playlist_url).grid(row=0, column=1, sticky="ew", padx=8)
        ttk.Button(url_row, text="Muat Playlist", command=self._start_load_playlist_items).grid(row=0, column=2)
        ttk.Button(url_row, text="Tambah URL", command=self._add_download_queue_item).grid(row=0, column=3, padx=(6, 0))

        folder_row = ttk.Frame(main)
        folder_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=4)
        folder_row.columnconfigure(1, weight=1)
        self._file_row(folder_row, 0, "Folder", self.download_dir, self._choose_download_dir)

        format_box = ttk.LabelFrame(main, text="Format download", padding=10)
        format_box.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 8))
        ttk.Radiobutton(format_box, text="Video MP4 terbaik", variable=self.download_format, value="video").pack(side="left", padx=(0, 14))
        ttk.Radiobutton(format_box, text="Audio MP3 saja", variable=self.download_format, value="audio").pack(side="left")

        self.download_queue_list = self._download_list_panel(
            main, 5, 0, "Antrian Download", self._remove_download_queue_items
        )
        self.downloaded_list = self._download_list_panel(main, 5, 1, "Sudah Terdownload", None)

        buttons = ttk.Frame(main)
        buttons.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Button(buttons, text="Download Antrian", style="Accent.TButton", command=self._start_playlist_download).pack(side="left")
        ttk.Button(buttons, text="Keluar", command=self.root.destroy).pack(side="right")


    def _section_header(self, parent: ttk.Frame, title: str, subtitle: str) -> None:
        hero = ttk.Frame(parent, style="Hero.TFrame", padding=(18, 14))
        hero.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        hero.columnconfigure(0, weight=1)
        ttk.Label(hero, text=title, style="HeroTitle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(hero, text=subtitle, style="HeroSubtitle.TLabel").grid(row=1, column=0, sticky="w", pady=(4, 0))

    def _media_list_panel(self, parent: ttk.Frame, row: int, column: int, title: str, add_command, remove_command, shuffle_command) -> Listbox:
        frame = ttk.LabelFrame(parent, text=title, padding=8)
        frame.grid(row=row, column=column, sticky="nsew", padx=(0, 6) if column == 0 else (6, 0))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        listbox = Listbox(frame, selectmode=EXTENDED, exportselection=False, height=7, relief="flat", borderwidth=0, highlightthickness=1, highlightbackground="#d8dee9", activestyle="none")
        listbox.grid(row=0, column=0, sticky="nsew")
        scrollbar_y = ttk.Scrollbar(frame, orient="vertical", command=listbox.yview)
        scrollbar_y.grid(row=0, column=1, sticky="ns")
        scrollbar_x = ttk.Scrollbar(frame, orient="horizontal", command=listbox.xview)
        scrollbar_x.grid(row=1, column=0, sticky="ew")
        listbox.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

        buttons = ttk.Frame(frame)
        buttons.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Button(buttons, text="Tambah", command=add_command).pack(side="left")
        ttk.Button(buttons, text="Hapus Terpilih", command=remove_command).pack(side="left", padx=6)
        ttk.Button(buttons, text="Acak", command=shuffle_command).pack(side="left")
        return listbox

    def _download_list_panel(self, parent: ttk.Frame, row: int, column: int, title: str, remove_command) -> Listbox:
        frame = ttk.LabelFrame(parent, text=title, padding=8)
        frame.grid(row=row, column=column, sticky="nsew", padx=(0, 6) if column == 0 else (6, 0))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        listbox = Listbox(frame, selectmode=EXTENDED, exportselection=False, height=8, relief="flat", borderwidth=0, highlightthickness=1, highlightbackground="#d8dee9", activestyle="none")
        listbox.grid(row=0, column=0, sticky="nsew")
        scrollbar_y = ttk.Scrollbar(frame, orient="vertical", command=listbox.yview)
        scrollbar_y.grid(row=0, column=1, sticky="ns")
        scrollbar_x = ttk.Scrollbar(frame, orient="horizontal", command=listbox.xview)
        scrollbar_x.grid(row=1, column=0, sticky="ew")
        listbox.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

        if remove_command is not None:
            ttk.Button(frame, text="Hapus Terpilih", command=remove_command).grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))
        return listbox

    def _build_progress_and_log(self, main: ttk.Frame, start_row: int) -> None:
        main.columnconfigure(0, weight=1)
        main.rowconfigure(start_row + 2, weight=1)
        progress_row = ttk.Frame(main)
        progress_row.grid(row=start_row, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        progress_row.columnconfigure(0, weight=1)
        self.progress_bar = ttk.Progressbar(progress_row, variable=self.progress, maximum=100)
        self.progress_bar.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.progress_label = ttk.Label(progress_row, text="0%")
        self.progress_label.grid(row=0, column=1, sticky="e")

        ttk.Label(main, textvariable=self.status).grid(row=start_row + 1, column=0, columnspan=3, sticky="w")
        log_frame = ttk.Frame(main)
        log_frame.grid(row=start_row + 2, column=0, columnspan=3, sticky="nsew", pady=(8, 0))
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.log = ttk.Treeview(
            log_frame, columns=("pesan",), show="headings", height=6,
            style="Treeview", selectmode="extended"
        )
        self.log.heading("pesan", text="Log")
        self.log.grid(row=0, column=0, sticky="nsew")
        self.log.bind("<Control-c>", self._copy_selected_log)
        self.log.bind("<Control-C>", self._copy_selected_log)
        log_scroll_y = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        log_scroll_y.grid(row=0, column=1, sticky="ns")
        log_scroll_x = ttk.Scrollbar(log_frame, orient="horizontal", command=self.log.xview)
        log_scroll_x.grid(row=1, column=0, sticky="ew")
        ttk.Button(log_frame, text="Salin log", command=self._copy_selected_log).grid(
            row=1, column=1, sticky="e", padx=(8, 0)
        )
        self.log.configure(yscrollcommand=log_scroll_y.set, xscrollcommand=log_scroll_x.set)

    def _file_row(self, parent: ttk.Frame, row: int, label: str, variable: StringVar, command) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=variable).grid(row=row, column=1, sticky="ew", padx=8, pady=4)
        ttk.Button(parent, text="Pilih...", command=command).grid(row=row, column=2, sticky="ew", pady=4)

    def _check_tools(self) -> None:
        missing: list[str] = []
        if not find_tool("ffmpeg"):
            missing.append("ffmpeg")
        if not find_ytdlp_command():
            missing.append("yt-dlp (jalankan pip install -r requirements.txt)")
        if not find_youtube_js_runtime():
            missing.append("Deno 2.3+ atau Node.js 22+ untuk dukungan YouTube")
        if missing:
            tools = ", ".join(missing)
            messagebox.showwarning("Komponen belum siap", f"Pasang komponen berikut: {tools}.")
            self.status.set(f"Komponen belum siap: {tools}.")

    def _choose_video(self) -> None:
        self._add_video_files()

    def _choose_audio(self) -> None:
        self._add_audio_files()

    def _add_video_files(self) -> None:
        paths = filedialog.askopenfilenames(title="Tambah satu atau banyak video", filetypes=VIDEO_EXTENSIONS)
        if paths:
            self.video_files.extend(Path(path) for path in paths)
            self._refresh_media_lists()
            self._suggest_output()
            self._log_duration("Video", self.video_files)

    def _add_audio_files(self) -> None:
        paths = filedialog.askopenfilenames(title="Tambah satu atau banyak audio", filetypes=AUDIO_EXTENSIONS)
        if paths:
            self.audio_files.extend(Path(path) for path in paths)
            self._refresh_media_lists()
            self._log_duration("Audio", self.audio_files)

    def _remove_selected_videos(self) -> None:
        self.video_files = self._remove_selected_paths(self.video_files, self.video_list)
        self._refresh_media_lists()

    def _remove_selected_audios(self) -> None:
        self.audio_files = self._remove_selected_paths(self.audio_files, self.audio_list)
        self._refresh_media_lists()

    def _remove_selected_paths(self, paths: list[Path], listbox: Listbox | None) -> list[Path]:
        if listbox is None:
            return paths
        selected = set(listbox.curselection())
        return [path for index, path in enumerate(paths) if index not in selected]

    def _shuffle_videos(self) -> None:
        random.shuffle(self.video_files)
        self._refresh_media_lists()
        self._add_log("Urutan video diacak.")

    def _shuffle_audios(self) -> None:
        random.shuffle(self.audio_files)
        self._refresh_media_lists()
        self._add_log("Urutan audio diacak.")

    def _shuffle_all_media(self) -> None:
        random.shuffle(self.video_files)
        random.shuffle(self.audio_files)
        self._refresh_media_lists()
        self._add_log("Urutan video dan audio diacak.")

    def _refresh_media_lists(self) -> None:
        self._refresh_path_list(self.video_list, self.video_files)
        self._refresh_path_list(self.audio_list, self.audio_files)
        self.video_path.set(self._selection_label(self.video_files) if self.video_files else "")
        self.audio_path.set(self._selection_label(self.audio_files) if self.audio_files else "")

    def _refresh_path_list(self, listbox: Listbox | None, paths: Sequence[Path]) -> None:
        if listbox is None:
            return
        listbox.delete(0, END)
        for index, path in enumerate(paths, start=1):
            listbox.insert(END, f"{index}. {display_media_name(path)}")

    def _choose_output(self) -> None:
        path = filedialog.asksaveasfilename(title="Simpan hasil", defaultextension=".mp4", filetypes=OUTPUT_EXTENSIONS)
        if path:
            self.output_path.set(path)

    def _choose_download_dir(self) -> None:
        path = filedialog.askdirectory(title="Pilih folder download")
        if path:
            self.download_dir.set(path)

    def _add_download_queue_item(self) -> None:
        url = self.playlist_url.get().strip()
        if not url:
            self._show_input_error("URL kosong", "Isi URL playlist YouTube terlebih dahulu.")
            return
        self.download_queue_items.append(DownloadItem(title=url, url=url))
        self._refresh_download_lists()
        self.playlist_url.set("")

    def _start_load_playlist_items(self) -> None:
        try:
            command = self._build_playlist_probe_command()
        except ValueError as exc:
            self._show_input_error("Input download belum lengkap", str(exc))
            return
        self.progress_bar.configure(mode="indeterminate")
        self.progress_bar.start(10)
        self.status.set("Memuat daftar lagu/video dari playlist...")
        self._add_log("Mengambil daftar item playlist dengan yt-dlp...")
        threading.Thread(target=self._load_playlist_items, args=(command,), daemon=True).start()

    def _build_playlist_probe_command(self) -> list[str]:
        yt_dlp = find_ytdlp_command()
        if not yt_dlp:
            raise ValueError("yt-dlp belum terpasang. Jalankan: pip install -r requirements.txt")
        js_runtime = find_youtube_js_runtime()
        if not js_runtime:
            raise ValueError(
                "YouTube memerlukan Deno 2.3+ atau Node.js 22+ yang tersedia di PATH."
            )
        return build_youtube_playlist_probe_command(
            yt_dlp, self.playlist_url.get(), js_runtime=js_runtime
        )

    def _load_playlist_items(self, command: list[str]) -> None:
        try:
            result = run_command(command)
        except OSError as exc:
            self.log_queue.put(f"GAGAL::Tidak dapat menjalankan yt-dlp: {exc}")
            return
        if result.returncode != 0:
            error = result.stderr.strip() or result.stdout.strip() or "yt-dlp gagal membaca playlist."
            self.log_queue.put(f"GAGAL::{error}")
            return
        try:
            items = parse_youtube_playlist_items(result.stdout)
        except json.JSONDecodeError as exc:
            self.log_queue.put(f"GAGAL::Metadata playlist tidak valid: {exc}")
            return
        if not items:
            self.log_queue.put("GAGAL::Playlist tidak berisi item yang bisa didownload.")
            return
        self.log_queue.put(f"QUEUE_ITEMS::{json.dumps([item.__dict__ for item in items])}")

    def _remove_download_queue_items(self) -> None:
        if self.download_queue_list is None:
            return
        selected = set(self.download_queue_list.curselection())
        self.download_queue_items = [
            item for index, item in enumerate(self.download_queue_items) if index not in selected
        ]
        self._refresh_download_lists()

    def _queued_download_items(self) -> list[DownloadItem]:
        return list(self.download_queue_items)

    def _refresh_download_lists(self) -> None:
        self._refresh_download_listbox(self.download_queue_list, self.download_queue_items)
        self._refresh_download_listbox(self.downloaded_list, self.downloaded_items)

    def _refresh_download_listbox(self, listbox: Listbox | None, items: Sequence[DownloadItem]) -> None:
        if listbox is None:
            return
        listbox.delete(0, END)
        for index, item in enumerate(items, start=1):
            listbox.insert(END, f"{index}. {item.title}")

    def _suggest_output(self) -> None:
        if self.output_path.get() or not self.video_files:
            return
        video = self.video_files[0]
        self.output_path.set(str(video.with_name(f"{video.stem}_gabung_audio.mp4")))

    def _selection_label(self, paths: Sequence[Path]) -> str:
        if len(paths) == 1:
            return str(paths[0])
        return f"{len(paths)} file dipilih: {paths[0].name} ... {paths[-1].name}"

    def _log_duration(self, label: str, paths: Sequence[Path]) -> None:
        duration = total_duration(paths)
        self._add_log(f"{label}: {len(paths)} file ({format_duration(duration)})")

    def _start_merge(self) -> None:
        try:
            command, expected_duration, cleanup_paths = self._build_ffmpeg_command()
        except ValueError as exc:
            self._show_input_error("Input belum lengkap", str(exc))
            return
        self._set_progress(0)
        self.progress_bar.configure(mode="determinate")
        if expected_duration is None:
            self.progress_bar.configure(mode="indeterminate")
            self.progress_bar.start(10)
        self.status.set("Memproses... jangan tutup aplikasi.")
        self._add_log("Menjalankan FFmpeg...")
        threading.Thread(target=self._run_merge, args=(command, expected_duration, cleanup_paths), daemon=True).start()

    def _start_playlist_download(self) -> None:
        try:
            commands = self._build_playlist_download_commands()
        except ValueError as exc:
            self._show_input_error("Input download belum lengkap", str(exc))
            return
        self._set_progress(0)
        self.progress_bar.configure(mode="indeterminate")
        self.progress_bar.start(10)
        self.status.set("Mengunduh antrian playlist... jangan tutup aplikasi.")
        self._add_log("Menjalankan yt-dlp untuk antrian download...")
        threading.Thread(target=self._run_playlist_downloads, args=(commands,), daemon=True).start()

    def _build_playlist_download_commands(self) -> list[tuple[DownloadItem, list[str]]]:
        yt_dlp = find_ytdlp_command()
        if not yt_dlp:
            raise ValueError("yt-dlp belum terpasang. Jalankan: pip install -r requirements.txt")
        js_runtime = find_youtube_js_runtime()
        if not js_runtime:
            raise ValueError(
                "YouTube memerlukan Deno 2.3+ atau Node.js 22+ yang tersedia di PATH."
            )
        items = self._queued_download_items()
        if not items:
            url = self.playlist_url.get().strip()
            if not url:
                raise ValueError("Tambahkan URL atau muat playlist terlebih dahulu.")
            command = build_youtube_playlist_command(
                yt_dlp,
                url,
                Path(self.download_dir.get()),
                self.download_format.get(),
                js_runtime=js_runtime,
            )
            return [(DownloadItem(title=url, url=url), command)]
        commands: list[tuple[DownloadItem, list[str]]] = []
        for item in items:
            command = build_youtube_item_command(
                yt_dlp,
                item.url,
                Path(self.download_dir.get()),
                self.download_format.get(),
                js_runtime=js_runtime,
            )
            commands.append((item, command))
        return commands

    def _build_playlist_download_command(self) -> list[str]:
        commands = self._build_playlist_download_commands()
        return commands[0][1]

    def _build_ffmpeg_command(self) -> tuple[list[str], float | None, list[Path]]:
        ffmpeg = find_tool("ffmpeg")
        if not ffmpeg:
            raise ValueError("FFmpeg tidak ditemukan di PATH.")
        output_name = self.output_path.get().strip()
        if not output_name:
            raise ValueError("Lokasi output belum dipilih.")
        output = Path(output_name)
        output_parent = output.expanduser().resolve().parent
        if not output_parent.is_dir():
            raise ValueError(f"Folder output tidak ditemukan: {output_parent}")
        if not self.video_files or any(not path.is_file() for path in self.video_files):
            raise ValueError("File video belum dipilih atau ada yang tidak ditemukan.")
        if not self.audio_files or any(not path.is_file() for path in self.audio_files):
            raise ValueError("File audio belum dipilih atau ada yang tidak ditemukan.")

        cleanup_paths: list[Path] = []
        video_input = self.video_files[0]
        audio_input = self.audio_files[0]
        video_is_concat_list = len(self.video_files) > 1
        audio_is_concat_list = len(self.audio_files) > 1
        if video_is_concat_list:
            video_input = write_concat_list(self.video_files)
            cleanup_paths.append(video_input)
        if audio_is_concat_list:
            audio_input = write_concat_list(self.audio_files)
            cleanup_paths.append(audio_input)

        command = [ffmpeg, "-y" if self.overwrite.get() else "-n"]
        command.extend(
            build_looped_input_args(
                video_input,
                audio_input,
                self.duration_mode.get(),
                video_is_concat_list=video_is_concat_list,
                audio_is_concat_list=audio_is_concat_list,
            )
        )

        video_gain = self.video_volume.get() / 100
        audio_gain = self.audio_volume.get() / 100
        filters: list[str] = []
        audio_inputs: list[str] = []
        if video_gain > 0:
            filters.append(f"[0:a]volume={video_gain:.2f}[vold]")
            audio_inputs.append("[vold]")
        filters.append(f"[1:a]volume={audio_gain:.2f}[anew]")
        audio_inputs.append("[anew]")
        filters.append(f"{''.join(audio_inputs)}amix=inputs={len(audio_inputs)}:duration=longest:dropout_transition=0[aout]")

        command.extend(["-filter_complex", ";".join(filters), "-map", "0:v:0", "-map", "[aout]", "-progress", "pipe:1", "-nostats"])
        command.append("-shortest")
        command.extend(["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)])
        return command, self._expected_duration(), cleanup_paths

    def _expected_duration(self) -> float | None:
        video_duration = total_duration(self.video_files)
        audio_duration = total_duration(self.audio_files)
        if self.duration_mode.get() == "video":
            return video_duration
        if self.duration_mode.get() == "audio":
            return audio_duration
        if video_duration is None or audio_duration is None:
            return None
        return min(video_duration, audio_duration)

    def _run_merge(self, command: list[str], expected_duration: float | None, cleanup_paths: Sequence[Path]) -> None:
        startupinfo = None
        if hasattr(subprocess, "STARTUPINFO"):
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return_code = 1
        output_lines: list[str] = []
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                startupinfo=startupinfo,
            )
            assert process.stdout is not None
            for line in process.stdout:
                stripped = line.strip()
                self._handle_progress_line(stripped, expected_duration)
                if not stripped.startswith(("frame=", "fps=", "out_time_ms=", "progress=")):
                    output_lines.append(stripped)
            return_code = process.wait()
        except Exception as exc:
            output_lines.append(f"Tidak dapat menjalankan FFmpeg: {exc}")
        finally:
            for path in cleanup_paths:
                path.unlink(missing_ok=True)
        if return_code == 0:
            self.log_queue.put("PROGRESS::100")
            self.log_queue.put("SELESAI::Berhasil membuat file output.")
        else:
            error = output_lines[-1] if output_lines else "FFmpeg gagal tanpa pesan."
            self.log_queue.put(f"GAGAL::{error}")

    def _run_playlist_downloads(self, commands: Sequence[tuple[DownloadItem, list[str]]]) -> None:
        self.log_queue.put("LOG::Memeriksa versi yt-dlp sebelum mengunduh playlist...")
        try:
            ensure_recent_ytdlp()
        except Exception as exc:
            self.log_queue.put(f"GAGAL::Pembaruan yt-dlp gagal: {exc}")
            return
        for item, command in commands:
            ok = self._run_playlist_download(item, command)
            if not ok:
                return
        self.log_queue.put("PROGRESS::100")
        self.log_queue.put("SELESAI::Antrian playlist berhasil diunduh.")

    def _run_playlist_download(self, item: DownloadItem, command: list[str]) -> bool:
        startupinfo = None
        if hasattr(subprocess, "STARTUPINFO"):
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return_code = 1
        output_lines: list[str] = []
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                startupinfo=startupinfo,
            )
        except OSError as exc:
            self.log_queue.put(f"GAGAL::Tidak dapat menjalankan yt-dlp: {exc}")
            return False
        assert process.stdout is not None
        for line in process.stdout:
            stripped = line.strip()
            self._handle_download_line(stripped)
            if stripped:
                output_lines.append(stripped)
        return_code = process.wait()
        saw_403 = any("403 Forbidden" in line for line in output_lines)
        already_used_android = "youtube:player_client=android" in command
        if saw_403 and not already_used_android:
            self.log_queue.put("LOG::YouTube menolak URL media (HTTP 403); mencoba ulang dengan client Android. Format fallback dapat memiliki resolusi lebih rendah.")
            self.log_queue.put("PROGRESS::0")
            return self._run_playlist_download(
                item, build_youtube_android_fallback_command(command)
            )
        if return_code == 0 and not saw_403:
            self.log_queue.put(f"DOWNLOAD_DONE::{json.dumps(item.__dict__)}")
            return True
        error = output_lines[-1] if output_lines else "yt-dlp gagal tanpa pesan."
        self.log_queue.put(f"GAGAL::{error}")
        return False

    def _handle_download_line(self, line: str) -> None:
        if line.startswith("download:"):
            percent_text = line.removeprefix("download:").strip().rstrip("%")
            try:
                self.log_queue.put(f"PROGRESS::{float(percent_text):.1f}")
            except ValueError:
                return
        elif line:
            self.log_queue.put(f"LOG::{line}")

    def _handle_progress_line(self, line: str, expected_duration: float | None) -> None:
        if expected_duration is None or expected_duration <= 0 or not line.startswith("out_time_ms="):
            return
        try:
            encoded_seconds = int(line.split("=", 1)[1]) / 1_000_000
        except ValueError:
            return
        percent = min(99.0, max(0.0, encoded_seconds / expected_duration * 100))
        self.log_queue.put(f"PROGRESS::{percent:.1f}")

    def _poll_log_queue(self) -> None:
        while not self.log_queue.empty():
            message = self.log_queue.get()
            if message.startswith("PROGRESS::"):
                self._set_progress(float(message.removeprefix("PROGRESS::")))
            elif message.startswith("LOG::"):
                self._add_log(message.removeprefix("LOG::"))
            elif message.startswith("QUEUE_ITEMS::"):
                self._add_loaded_queue_items(message.removeprefix("QUEUE_ITEMS::"))
            elif message.startswith("DOWNLOAD_DONE::"):
                self._mark_download_done(message.removeprefix("DOWNLOAD_DONE::"))
            elif message.startswith("SELESAI::"):
                self.progress_bar.stop()
                self.progress_bar.configure(mode="determinate")
                self._set_progress(100)
                self.status.set(message.removeprefix("SELESAI::"))
                self._add_log(self.status.get())
                messagebox.showinfo("Selesai", self.status.get())
            elif message.startswith("GAGAL::"):
                self.progress_bar.stop()
                self.progress_bar.configure(mode="determinate")
                self.status.set("Proses gagal. Lihat log.")
                error_message = message.removeprefix("GAGAL::")
                self._add_log(error_message)
                self._backup_error_logs()
                messagebox.showerror("Gagal", error_message)
        self.root.after(200, self._poll_log_queue)

    def _mark_download_done(self, payload: str) -> None:
        data = json.loads(payload)
        item = DownloadItem(title=str(data["title"]), url=str(data["url"]))
        self.downloaded_items.append(item)
        self.download_queue_items = [queued for queued in self.download_queue_items if queued.url != item.url]
        self._refresh_download_lists()
        self._add_log(f"Selesai download: {item.title}")

    def _add_loaded_queue_items(self, payload: str) -> None:
        data = json.loads(payload)
        self.download_queue_items.extend(DownloadItem(title=str(item["title"]), url=str(item["url"])) for item in data)
        self._refresh_download_lists()
        self.progress_bar.stop()
        self.progress_bar.configure(mode="determinate")
        self.status.set(f"Berhasil memuat {len(data)} item ke antrian download.")
        self._add_log(self.status.get())

    def _set_progress(self, percent: float) -> None:
        self.progress.set(percent)
        self.progress_label.configure(text=f"{percent:.0f}%")

    def _add_log(self, message: str) -> None:
        self.log.insert("", "end", values=(message,))
        self.log.yview_moveto(1)

    def _copy_selected_log(self, _event=None) -> str:
        selected = self.log.selection()
        items = selected or self.log.get_children()
        lines = [
            str(self.log.item(item, "values")[0])
            for item in items
            if self.log.item(item, "values")
        ]
        if not lines:
            self.status.set("Belum ada log untuk disalin.")
            return "break"
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(lines))
            self.root.update_idletasks()
        except Exception as exc:
            self.status.set(f"Gagal menyalin log: {exc}")
            return "break"
        self.status.set(f"{len(lines)} baris log disalin. Tekan Ctrl+V untuk menempel.")
        return "break"

    def _backup_error_logs(self) -> Path | None:
        lines = [
            str(self.log.item(item, "values")[0])
            for item in self.log.get_children()
            if self.log.item(item, "values")
        ]
        try:
            path = backup_error_log(lines)
        except OSError as exc:
            self._add_log(f"Gagal menyimpan backup log: {exc}")
            return None
        self._add_log(f"Backup log error disimpan: {path}")
        return path

    def _show_input_error(self, title: str, message: str) -> None:
        self._add_log(f"{title}: {message}")
        self._backup_error_logs()
        messagebox.showerror(title, message)


class SimpleVar:
    """Small variable wrapper matching Tkinter Variable.get for shared command builders."""

    def __init__(self, value: Any = None) -> None:
        self.value = value

    def get(self) -> Any:
        return self.value

    def set(self, value: Any) -> None:
        self.value = value


class WebMergerApp:
    """Headless application state used by the local web UI."""

    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.video_files: list[Path] = []
        self.audio_files: list[Path] = []
        self.media_pairs: list[MediaPair] = []
        self.download_queue_items: list[DownloadItem] = []
        self.downloaded_items: list[DownloadItem] = []
        self.output_path = SimpleVar("")
        self.playlist_url = SimpleVar("")
        self.download_dir = SimpleVar(str(Path.home() / "Downloads"))
        self.download_format = SimpleVar("video")
        self.duration_mode = SimpleVar("shortest")
        self.video_volume = SimpleVar(0)
        self.audio_volume = SimpleVar(100)
        self.overwrite = SimpleVar(True)
        self.pair_output_dir = SimpleVar(str(Path.home()))
        self.status = "Pilih file video dan audio untuk mulai."
        self.progress = 0.0
        self.logs: list[str] = []
        self.lock = threading.Lock()
        self.openai_api_key = load_openai_api_key()
        self.gemini_api_key = load_gemini_api_key()
        self.short_output_dir = SimpleVar(str(Path.home() / "Downloads" / "VideoPendek"))
        self.short_video: dict[str, Any] = {
            "status": "idle",
            "message": "",
            "candidates": [],
            "title": "",
            "duration": 0,
        }
        self.short_work_dir: str | None = None
        self.short_source_path: str | None = None
        self.short_analysis_id = ""
        self._check_tools()
        atexit.register(self._cleanup_shorts_workspace)

    def _cleanup_shorts_workspace(self) -> None:
        cleanup_work_directory(self.short_work_dir)

    def _check_tools(self) -> None:
        missing = []
        if not find_tool("ffmpeg"):
            missing.append("ffmpeg")
        if not find_ytdlp_command():
            missing.append("yt-dlp (pip install -r requirements.txt)")
        if not find_youtube_js_runtime():
            missing.append("Deno 2.3+ atau Node.js 22+ untuk dukungan YouTube")
        if missing:
            self.status = "Komponen belum siap: " + ", ".join(missing)
            self._add_log(self.status)

    def state(self) -> dict[str, Any]:
        with self.lock:
            return {
                "mode": self.mode,
                "video_files": [str(path) for path in self.video_files],
                "audio_files": [str(path) for path in self.audio_files],
                "media_pairs": [
                    {"video": str(pair.video), "audio": str(pair.audio) if pair.audio else None}
                    for pair in self.media_pairs
                ],
                "download_queue_items": [item.__dict__ for item in self.download_queue_items],
                "downloaded_items": [item.__dict__ for item in self.downloaded_items],
                "download_dir": self.download_dir.get(),
                "output_path": self.output_path.get(),
                "pair_output_dir": self.pair_output_dir.get(),
                "status": self.status,
                "progress": self.progress,
                "log": self.logs[-250:],
                "short_video": {
                    **self.short_video,
                    "analysis_id": self.short_analysis_id,
                    "api_key_configured": bool(self.openai_api_key),
                    "provider": getattr(self, "short_provider", "gemini"),
                    "gemini_api_key_configured": bool(self.gemini_api_key),
                    "output_dir": self.short_output_dir.get(),
                    "candidates": [dict(item) for item in self.short_video.get("candidates", [])],
                },
            }

    def add_media(self, kind: str, paths: Sequence[str]) -> None:
        files = [Path(path) for path in paths]
        with self.lock:
            if kind == "video":
                self.video_files.extend(files)
                self.media_pairs.extend(MediaPair(video=file) for file in files)
                if not self.output_path.get() and self.video_files:
                    video = self.video_files[0]
                    self.output_path.set(str(video.with_name(f"{video.stem}_gabung_audio.mp4")))
            elif kind == "audio":
                self.audio_files.extend(files)
            else:
                raise ValueError("Jenis media tidak valid.")
        self._add_log(f"{kind.title()}: {len(files)} file ditambahkan.")

    def remove(self, kind: str, indices: Sequence[int]) -> None:
        selected = set(indices)
        with self.lock:
            if kind == "videos":
                self.video_files = [path for index, path in enumerate(self.video_files) if index not in selected]
                self.media_pairs = [pair for index, pair in enumerate(self.media_pairs) if index not in selected]
            elif kind == "audios":
                removed = {path for index, path in enumerate(self.audio_files) if index in selected}
                self.audio_files = [path for index, path in enumerate(self.audio_files) if index not in selected]
                self.media_pairs = [
                    MediaPair(pair.video, None) if pair.audio in removed else pair for pair in self.media_pairs
                ]
            elif kind == "queue":
                self.download_queue_items = [item for index, item in enumerate(self.download_queue_items) if index not in selected]
            else:
                raise ValueError("Jenis daftar tidak valid.")

    def shuffle(self, kind: str) -> None:
        with self.lock:
            if kind in ("videos", "all"):
                random.shuffle(self.media_pairs)
                self.video_files = [pair.video for pair in self.media_pairs]
            if kind in ("audios", "all"):
                random.shuffle(self.audio_files)
        self._add_log("Urutan media diacak.")

    def pair_by_order(self) -> None:
        with self.lock:
            self.media_pairs = [
                MediaPair(video, self.audio_files[index] if index < len(self.audio_files) else None)
                for index, video in enumerate(self.video_files)
            ]
        self._add_log("Video dan audio dipasangkan berdasarkan urutan.")

    def set_pair(self, index: int, audio: str | None) -> None:
        with self.lock:
            if not 0 <= index < len(self.media_pairs):
                raise ValueError("Pasangan video tidak ditemukan.")
            audio_path = Path(audio) if audio else None
            if audio_path is not None and audio_path not in self.audio_files:
                raise ValueError("Audio yang dipilih tidak ada di daftar audio.")
            current = self.media_pairs[index]
            self.media_pairs[index] = MediaPair(current.video, audio_path)

    def clear_pairs(self) -> None:
        with self.lock:
            self.media_pairs = [MediaPair(video) for video in self.video_files]
        self._add_log("Semua pasangan audio dikosongkan.")

    def start_pair_merge(self, data: dict[str, Any]) -> None:
        output_dir = Path(str(data.get("output_dir", ""))).expanduser()
        if not output_dir.is_dir():
            raise ValueError("Folder output pasangan belum dipilih atau tidak ditemukan.")
        duration_mode = str(data.get("duration_mode", "shortest"))
        if duration_mode not in {"shortest", "video", "audio"}:
            raise ValueError("Mode durasi tidak valid.")
        video_volume = int(data.get("video_volume", 0))
        audio_volume = int(data.get("audio_volume", 100))
        if not 0 <= video_volume <= 100 or not 0 <= audio_volume <= 150:
            raise ValueError("Nilai volume tidak valid.")
        ffmpeg = find_tool("ffmpeg")
        if not ffmpeg:
            raise ValueError("FFmpeg tidak ditemukan di PATH.")
        with self.lock:
            pairs = list(self.media_pairs)
        if not pairs:
            raise ValueError("Belum ada video untuk dipasangkan.")
        if any(pair.audio is None for pair in pairs):
            raise ValueError("Semua video harus memiliki audio sebelum diproses.")
        if any(not pair.video.is_file() or pair.audio is None or not pair.audio.is_file() for pair in pairs):
            raise ValueError("Ada file video atau audio pasangan yang tidak ditemukan.")
        outputs = pair_output_paths(pairs, output_dir.resolve())
        jobs = [
            PairMergeJob(pair.video, pair.audio, output, *build_pair_ffmpeg_command(
                ffmpeg, pair, output, duration_mode, video_volume, audio_volume, bool(data.get("overwrite", True))
            ))
            for pair, output in zip(pairs, outputs, strict=True)
        ]
        self.pair_output_dir.set(str(output_dir))
        self.progress = 0
        self.status = f"Memproses {len(jobs)} pasangan secara berurutan... jangan tutup aplikasi."
        self._add_log("Memulai proses gabung per file secara berurutan agar penggunaan CPU tetap ringan.")
        threading.Thread(target=self._run_pair_merges, args=(jobs,), daemon=True).start()

    def add_url(self, url: str) -> None:
        clean_url = url.strip()
        if not clean_url:
            raise ValueError("URL playlist YouTube belum diisi.")
        with self.lock:
            self.download_queue_items.append(DownloadItem(title=clean_url, url=clean_url))
        self._add_log("URL ditambahkan ke antrian download.")

    def load_playlist(self, url: str) -> None:
        self.playlist_url.set(url)
        command = MergerApp._build_playlist_probe_command(self)  # reuse validated builder
        self.status = "Memuat daftar lagu/video dari playlist..."
        self._add_log("Mengambil daftar item playlist dengan yt-dlp...")
        threading.Thread(target=self._load_playlist_items, args=(command,), daemon=True).start()

    def start_merge(self, data: dict[str, Any]) -> None:
        self.output_path.set(str(data.get("output", "")))
        self.duration_mode.set(str(data.get("duration_mode", "shortest")))
        self.video_volume.set(int(data.get("video_volume", 0)))
        self.audio_volume.set(int(data.get("audio_volume", 100)))
        self.overwrite.set(bool(data.get("overwrite", True)))
        command, expected_duration, cleanup_paths = MergerApp._build_ffmpeg_command(self)
        self.progress = 0
        self.status = "Memproses... jangan tutup aplikasi."
        self._add_log("Menjalankan FFmpeg...")
        threading.Thread(target=self._run_merge, args=(command, expected_duration, cleanup_paths), daemon=True).start()

    def start_download(self, url: str, media_format: str) -> None:
        self.playlist_url.set(url)
        self.download_format.set(media_format)
        commands = MergerApp._build_playlist_download_commands(self)
        self.progress = 0
        self.status = "Mengunduh antrian playlist... jangan tutup aplikasi."
        self._add_log("Menjalankan yt-dlp untuk antrian download...")
        threading.Thread(target=self._run_playlist_downloads, args=(commands,), daemon=True).start()

    _queued_download_items = MergerApp._queued_download_items
    _expected_duration = MergerApp._expected_duration
    _build_ffmpeg_command = MergerApp._build_ffmpeg_command
    _build_playlist_download_commands = MergerApp._build_playlist_download_commands
    _build_playlist_probe_command = MergerApp._build_playlist_probe_command

    def _load_playlist_items(self, command: list[str]) -> None:
        try:
            result = run_command(command)
        except OSError as exc:
            self._fail(f"Tidak dapat menjalankan yt-dlp: {exc}")
            return
        if result.returncode != 0:
            self._fail(result.stderr.strip() or result.stdout.strip() or "yt-dlp gagal membaca playlist.")
            return
        try:
            items = parse_youtube_playlist_items(result.stdout)
        except json.JSONDecodeError as exc:
            self._fail(f"Metadata playlist tidak valid: {exc}")
            return
        with self.lock:
            self.download_queue_items.extend(items)
            self.status = f"Berhasil memuat {len(items)} item ke antrian download."
        self._add_log(self.status)

    def _run_merge(self, command: list[str], expected_duration: float | None, cleanup_paths: Sequence[Path]) -> None:
        try:
            MergerApp._run_merge(self, command, expected_duration, cleanup_paths)
        except Exception as exc:
            self._fail(str(exc))

    def _run_pair_merges(self, jobs: Sequence[PairMergeJob]) -> None:
        """Run one FFmpeg process at a time to keep batch resource usage predictable."""
        succeeded = 0
        failed: list[str] = []
        total = len(jobs)
        for index, job in enumerate(jobs, start=1):
            self.status = f"Memproses pasangan {index}/{total}: {job.video.name}"
            self._add_log(f"[{index}/{total}] {job.video.name} + {job.audio.name}")
            if self._run_pair_merge_job(job, index, total):
                succeeded += 1
            else:
                failed.append(job.video.name)
        self._set_progress(100)
        if failed:
            self._fail(f"Selesai: {succeeded}/{total} pasangan berhasil. Gagal: {', '.join(failed)}.")
        else:
            self.status = f"Berhasil membuat {succeeded} file output."
            self._add_log(self.status)

    def _run_pair_merge_job(self, job: PairMergeJob, index: int, total: int) -> bool:
        startupinfo = None
        if hasattr(subprocess, "STARTUPINFO"):
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        output_lines: list[str] = []
        try:
            process = subprocess.Popen(
                job.command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, startupinfo=startupinfo
            )
            assert process.stdout is not None
            for line in process.stdout:
                stripped = line.strip()
                if stripped.startswith("out_time_ms=") and job.expected_duration and job.expected_duration > 0:
                    try:
                        item_progress = min(99.0, int(stripped.split("=", 1)[1]) / 1_000_000 / job.expected_duration * 100)
                        self._set_progress(((index - 1) + item_progress / 100) / total * 100)
                    except ValueError:
                        pass
                elif stripped and not stripped.startswith(("frame=", "fps=", "progress=")):
                    output_lines.append(stripped)
            return_code = process.wait()
        except OSError as exc:
            self._add_log(f"Gagal menjalankan {job.video.name}: {exc}")
            return False
        if return_code == 0:
            self._set_progress(index / total * 100)
            self._add_log(f"Selesai: {job.output.name}")
            return True
        error = output_lines[-1] if output_lines else "FFmpeg gagal tanpa pesan."
        self._add_log(f"Gagal {job.video.name}: {error}")
        return False

    def _run_playlist_downloads(self, commands: Sequence[tuple[DownloadItem, list[str]]]) -> None:
        self._add_log("Memeriksa versi yt-dlp sebelum mengunduh playlist...")
        try:
            ensure_recent_ytdlp()
        except Exception as exc:
            self._fail(f"Pembaruan yt-dlp gagal: {exc}")
            return
        for item, command in commands:
            if not self._run_playlist_download(item, command):
                return
        self._set_progress(100)
        self.status = "Antrian playlist berhasil diunduh."
        self._add_log(self.status)

    def _run_playlist_download(self, item: DownloadItem, command: list[str]) -> bool:
        return MergerApp._run_playlist_download(self, item, command)

    def _handle_progress_line(self, line: str, expected_duration: float | None) -> None:
        if expected_duration is None or expected_duration <= 0 or not line.startswith("out_time_ms="):
            return
        try:
            encoded_seconds = int(line.split("=", 1)[1]) / 1_000_000
        except ValueError:
            return
        self._set_progress(min(99.0, max(0.0, encoded_seconds / expected_duration * 100)))

    def _handle_download_line(self, line: str) -> None:
        if line.startswith("download:"):
            try:
                self._set_progress(float(line.removeprefix("download:").strip().rstrip("%")))
            except ValueError:
                pass
        elif line:
            self._add_log(line)

    def _mark_download_done(self, payload: str) -> None:
        data = json.loads(payload)
        item = DownloadItem(title=str(data["title"]), url=str(data["url"]))
        with self.lock:
            self.downloaded_items.append(item)
            self.download_queue_items = [queued for queued in self.download_queue_items if queued.url != item.url]
        self._add_log(f"Selesai download: {item.title}")

    def _set_progress(self, percent: float) -> None:
        with self.lock:
            self.progress = round(percent, 1)


    def save_openai_key(self, key: str) -> None:
        store_openai_api_key(key)
        with self.lock:
            self.openai_api_key = key.strip()
        self._add_log("OpenAI API key tersimpan di Windows Credential Manager.")

    def clear_openai_key(self) -> None:
        delete_saved_openai_api_key()
        with self.lock:
            self.openai_api_key = None
        self._add_log("OpenAI API key dihapus dari Windows Credential Manager.")

    def save_gemini_key(self, key: str) -> None:
        store_gemini_api_key(key)
        with self.lock:
            self.gemini_api_key = key.strip()
        self._add_log("Gemini API key tersimpan di Windows Credential Manager.")

    def clear_gemini_key(self) -> None:
        delete_saved_gemini_api_key()
        with self.lock:
            self.gemini_api_key = None
        self._add_log("Gemini API key dihapus dari Windows Credential Manager.")

    def analyze_shorts(
        self, url: str, clip_count: int, keywords: str | Sequence[str],
        provider: str = "gemini", model: str = "gemini-helium",
    ) -> None:
        clean_url = validate_youtube_url(url)
        try:
            count = int(clip_count)
        except (TypeError, ValueError) as exc:
            raise ValueError("Jumlah klip harus berupa angka.") from exc
        if not 1 <= count <= 20:
            raise ValueError("Jumlah klip harus antara 1 sampai 20.")
        if isinstance(keywords, str):
            terms = [term.strip() for term in re.split(r"[,;\n]+", keywords) if term.strip()]
        else:
            terms = [str(term).strip() for term in keywords if str(term).strip()]
        if len(terms) > 20:
            raise ValueError("Maksimal 20 kata kunci.")
        with self.lock:
            provider = provider.lower().strip()
            if provider not in ("gemini", "openai"):
                raise ValueError("Pilih Gemini atau OpenAI sebagai penyedia analisis.")
            if provider == "gemini" and model not in {"gemini-helium", "gemini-4-neon", "gemini-4-carbon"}:
                raise ValueError("Pilih model Gemini yang tersedia di daftar aplikasi.")
            api_key = self.gemini_api_key if provider == "gemini" else self.openai_api_key
            if not api_key:
                raise ValueError(f"Simpan API key {provider.title()} sebelum memulai analisis.")
            if self.short_video.get("status") in ("downloading", "analyzing", "exporting"):
                raise ValueError("Tunggu proses Video Pendek yang sedang berjalan.")
            old_work_dir = self.short_work_dir
            self.short_work_dir = None
            self.short_source_path = None
            self.short_analysis_id = ""
            self.short_video = {
                "status": "analyzing",
                "message": "Menyiapkan analisis video...",
                "candidates": [],
                "title": "",
                "duration": 0,
                "provider": provider,
                "model": model if provider == "gemini" else "OpenAI",
            }
        cleanup_work_directory(old_work_dir)
        threading.Thread(
            target=self._run_shorts_analysis,
            args=(api_key, clean_url, count, terms, provider, model),
            daemon=True,
        ).start()

    def _shorts_progress(self, message: str) -> None:
        with self.lock:
            self.short_video["message"] = message

    def _run_shorts_analysis(
        self, api_key: str, url: str, count: int, keywords: list[str],
        provider: str = "gemini", model: str = "gemini-helium",
    ) -> None:
        if provider == "gemini":
            service = GeminiShortsService(api_key, progress=self._shorts_progress, model=model)
        else:
            service = OpenAIShortsService(api_key, progress=self._shorts_progress)
        try:
            result = service.analyze(url, count, keywords)
            with self.lock:
                self.short_work_dir = result["work_dir"]
                self.short_source_path = result["source_path"]
                self.short_analysis_id = datetime.now().strftime("%Y%m%d%H%M%S%f")
                self.short_video = {
                    "status": "ready",
                    "message": f"Analisis selesai. {len(result['candidates'])} kandidat siap ditinjau.",
                    "candidates": result["candidates"],
                    "title": result["title"],
                    "duration": result["duration"],
                    "provider": provider,
                    "model": model if provider == "gemini" else "OpenAI",
                }
            self._add_log(f"Analisis momen selesai untuk: {result['title']}")
        except Exception as exc:
            cleanup_work_directory(service.work_dir)
            message = str(exc)[:1200]
            with self.lock:
                self.short_video["status"] = "error"
                self.short_video["message"] = f"Analisis gagal: {message}"
            self._fail(f"Analisis Video Pendek gagal: {message}")

    def export_shorts(self, ids: Sequence[str], output_dir: str) -> None:
        selected = [str(item) for item in ids]
        destination = output_dir.strip()
        with self.lock:
            if self.short_video.get("status") != "ready" or not self.short_video.get("candidates"):
                raise ValueError("Analisis momen belum menghasilkan kandidat.")
            if not self.short_work_dir or not self.short_source_path:
                raise ValueError("Sumber video untuk ekspor sudah tidak tersedia. Analisis ulang.")
            if not selected:
                raise ValueError("Pilih minimal satu kandidat klip.")
            if not destination:
                raise ValueError("Tentukan folder hasil klip.")
            source_path = self.short_source_path
            candidates = [dict(item) for item in self.short_video["candidates"]]
            work_dir = self.short_work_dir
            self.short_video["status"] = "exporting"
            self.short_video["message"] = "Mengekspor klip terpilih..."
            self.short_output_dir.set(destination)
        threading.Thread(
            target=self._run_shorts_export,
            args=(source_path, candidates, selected, destination, work_dir),
            daemon=True,
        ).start()

    def _run_shorts_export(
        self, source_path: str, candidates: list[dict[str, Any]], selected: list[str],
        output_dir: str, work_dir: str
    ) -> None:
        try:
            outputs = export_short_clips(source_path, candidates, selected, output_dir)
            with self.lock:
                self.short_video["status"] = "ready"
                self.short_video["message"] = f"Berhasil mengekspor {len(outputs)} klip."
            self._add_log("Klip tersimpan: " + ", ".join(outputs))
        except Exception as exc:
            message = str(exc)[:1200]
            with self.lock:
                self.short_video["status"] = "ready"
                self.short_video["message"] = f"Ekspor gagal: {message}"
            self._fail(f"Ekspor Video Pendek gagal: {message}")

    def _add_log(self, message: str) -> None:
        with self.lock:
            self.logs.append(message)

    def _fail(self, message: str) -> None:
        with self.lock:
            self.status = "Proses gagal. Lihat log."
            self.logs.append(message)
            snapshot = list(self.logs)
        try:
            path = backup_error_log(snapshot)
        except OSError as exc:
            with self.lock:
                self.logs.append(f"Gagal menyimpan backup log: {exc}")
            return
        with self.lock:
            self.logs.append(f"Backup log error disimpan: {path}")

    @property
    def log_queue(self):
        class QueueProxy:
            def __init__(self, app: WebMergerApp) -> None:
                self.app = app
            def put(self, message: str) -> None:
                if message.startswith("PROGRESS::"):
                    self.app._set_progress(float(message.removeprefix("PROGRESS::")))
                elif message.startswith("SELESAI::"):
                    self.app.status = message.removeprefix("SELESAI::")
                    self.app._add_log(self.app.status)
                elif message.startswith("GAGAL::"):
                    self.app._fail(message.removeprefix("GAGAL::"))
                elif message.startswith("DOWNLOAD_DONE::"):
                    self.app._mark_download_done(message.removeprefix("DOWNLOAD_DONE::"))
                elif message.startswith("LOG::"):
                    self.app._add_log(message.removeprefix("LOG::"))
        return QueueProxy(self)


class LocalWebHandler(BaseHTTPRequestHandler):
    app_state: WebMergerApp

    def log_message(self, format: str, *args: Any) -> None:
        if self.app_state.mode == "development":
            super().log_message(format, *args)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/":
            self._send(200, WEB_INDEX_HTML, "text/html; charset=utf-8")
        elif path == "/app.js":
            self._send(200, WEB_APP_JS, "application/javascript; charset=utf-8")
        elif path == "/static/style.css":
            self._send(200, load_asset("style.css"), "text/css; charset=utf-8")
        elif path == "/api/state":
            self._json(200, self.app_state.state())
        elif path == "/short-source":
            self._send_short_source()
        else:
            self._json(404, {"error": "Halaman tidak ditemukan."})

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(length) or b"{}")
            self._route_post(urlparse(self.path).path, data)
        except ValueError as exc:
            self.app_state._fail(str(exc))
            self._json(400, {"error": str(exc)})
        except Exception as exc:
            self.app_state._fail(str(exc))
            self._json(500, {"error": str(exc)})

    def _route_post(self, path: str, data: dict[str, Any]) -> None:
        app = self.app_state
        if path == "/api/add_media":
            app.add_media(str(data.get("kind", "")), data.get("paths", []))
        elif path == "/api/remove":
            app.remove(str(data.get("kind", "")), [int(i) for i in data.get("indices", [])])
        elif path == "/api/shuffle":
            app.shuffle(str(data.get("kind", "")))
        elif path == "/api/pair_by_order":
            app.pair_by_order()
        elif path == "/api/set_pair":
            app.set_pair(int(data.get("index", -1)), data.get("audio"))
        elif path == "/api/clear_pairs":
            app.clear_pairs()
        elif path == "/api/add_url":
            app.add_url(str(data.get("url", "")))
        elif path == "/api/load_playlist":
            app.load_playlist(str(data.get("url", "")))
        elif path == "/api/set_download_dir":
            app.download_dir.set(str(data.get("path", "")))
        elif path == "/api/set_pair_output_dir":
            app.pair_output_dir.set(str(data.get("path", "")))
        elif path == "/api/merge":
            app.start_merge(data)
        elif path == "/api/pair_merge":
            app.start_pair_merge(data)
        elif path == "/api/download":
            app.start_download(str(data.get("url", "")), str(data.get("media_format", "video")))
        elif path == "/api/save_openai_key":
            app.save_openai_key(str(data.get("key", "")))
        elif path == "/api/clear_openai_key":
            app.clear_openai_key()
        elif path == "/api/save_gemini_key":
            app.save_gemini_key(str(data.get("key", "")))
        elif path == "/api/clear_gemini_key":
            app.clear_gemini_key()
        elif path == "/api/analyze_shorts":
            app.analyze_shorts(
                str(data.get("url", "")),
                data.get("clip_count", 5),
                str(data.get("keywords", "")),
                str(data.get("provider", "gemini")),
                str(data.get("model", "gemini-helium")),
            )
        elif path == "/api/export_shorts":
            app.export_shorts(data.get("ids", []), str(data.get("output_dir", "")))
        else:
            self._json(404, {"error": "Endpoint tidak ditemukan."})
            return
        self._json(200, {"ok": True})


    def _send_short_source(self) -> None:
        source_path = self.app_state.short_source_path
        if not source_path or not Path(source_path).is_file():
            self._json(404, {"error": "Sumber video untuk pratinjau tidak tersedia."})
            return
        source = Path(source_path)
        size = source.stat().st_size
        start, end, status_code = 0, size - 1, 200
        requested = self.headers.get("Range", "")
        if requested.startswith("bytes="):
            try:
                left, right = requested.removeprefix("bytes=").split(",", 1)[0].split("-", 1)
                if left:
                    start = int(left)
                    end = int(right) if right else size - 1
                else:
                    suffix = int(right)
                    start = max(0, size - suffix)
                if start < 0 or end < start or start >= size:
                    raise ValueError
                end = min(end, size - 1)
                status_code = 206
            except (ValueError, TypeError):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        length = end - start + 1
        self.send_response(status_code)
        import mimetypes
        content_type = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        if status_code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with source.open("rb") as file:
                file.seek(start)
                remaining = length
                while remaining:
                    block = file.read(min(1024 * 1024, remaining))
                    if not block:
                        break
                    self.wfile.write(block)
                    remaining -= len(block)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _json(self, code: int, payload: dict[str, Any]) -> None:
        self._send(code, json.dumps(payload), "application/json; charset=utf-8")

    def _send(self, code: int, body: str, content_type: str) -> None:
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class PyWebViewApi:
    """Native file dialogs exposed to JavaScript through PyWebView.

    Keep this object free of PyWebView window references. PyWebView reflects
    public API objects for JavaScript exposure; storing the native window on the
    API object can make that reflection walk platform accessibility objects
    recursively on Windows.
    """

    def choose_videos(self) -> list[str]:
        return self._ask_open_filenames("Pilih video", VIDEO_EXTENSIONS)

    def choose_audios(self) -> list[str]:
        return self._ask_open_filenames("Pilih audio", AUDIO_EXTENSIONS)

    def choose_output(self) -> str:
        root = self._dialog_root()
        try:
            return filedialog.asksaveasfilename(
                parent=root,
                title="Simpan hasil",
                defaultextension=".mp4",
                filetypes=OUTPUT_EXTENSIONS,
            )
        finally:
            root.destroy()

    def choose_download_dir(self) -> str:
        root = self._dialog_root()
        try:
            return filedialog.askdirectory(parent=root, title="Pilih folder download")
        finally:
            root.destroy()

    def choose_output_dir(self) -> str:
        root = self._dialog_root()
        try:
            return filedialog.askdirectory(parent=root, title="Pilih folder output pasangan")
        finally:
            root.destroy()

    def _ask_open_filenames(self, title: str, filetypes: Sequence[tuple[str, str]]) -> list[str]:
        root = self._dialog_root()
        try:
            return list(filedialog.askopenfilenames(parent=root, title=title, filetypes=filetypes))
        finally:
            root.destroy()

    def _dialog_root(self) -> Tk:
        root = Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        return root


def run_local_web_app(mode: str) -> None:
    app_state = WebMergerApp(mode)
    LocalWebHandler.app_state = app_state
    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalWebHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"
    if mode == "development":
        app_state._add_log(f"Server development aktif di {url}")
    try:
        import webview
    except ImportError as exc:
        raise SystemExit("PyWebView belum terinstall. Jalankan: pip install pywebview") from exc
    api = PyWebViewApi()
    webview.create_window(APP_TITLE, url, js_api=api, width=1100, height=760)
    if mode == "development" and os.environ.get("ATK_OPEN_BROWSER") == "1":
        webbrowser.open(url)
    webview.start(debug=mode == "development")
    server.shutdown()

def main() -> None:
    parser = argparse.ArgumentParser(description="Jalankan aplikasi web lokal offline.")
    parser.add_argument("--mode", choices=("development", "production"), default=os.environ.get("ATK_MODE", "production"))
    parser.add_argument("--legacy-tk", action="store_true", help="Jalankan UI Tkinter lama untuk kompatibilitas darurat.")
    args = parser.parse_args()
    if args.legacy_tk:
        root = Tk()
        MergerApp(root)
        root.mainloop()
        return
    run_local_web_app(args.mode)


if __name__ == "__main__":
    main()
