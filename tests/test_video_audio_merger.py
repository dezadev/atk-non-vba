from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from unittest import TestCase
from unittest.mock import patch

import video_audio_merger as merger
from atk import tools as shared_tools


class FakeVar:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value


class FakeListbox:
    def __init__(self, values):
        self.values = list(values)

    def size(self):
        return len(self.values)

    def get(self, index):
        return self.values[index]


class VideoAudioMergerTests(TestCase):
    def test_recent_ytdlp_version_is_not_updated(self):
        version = merger.datetime.now().strftime("%Y.%m.%d")
        with (
            patch.object(shared_tools, "find_ytdlp_command", return_value=[sys.executable, "-m", "yt_dlp"]),
            patch.object(
                shared_tools,
                "run_command",
                return_value=subprocess.CompletedProcess([], 0, stdout=version + "\n", stderr=""),
            ) as run,
        ):
            self.assertEqual(merger.ensure_recent_ytdlp(), version)
        run.assert_called_once_with([sys.executable, "-m", "yt_dlp", "--version"])

    def test_stale_ytdlp_version_updates_from_pypi_and_verifies(self):
        current_version = merger.datetime.now().strftime("%Y.%m.%d")
        results = [
            subprocess.CompletedProcess([], 0, stdout="2020.01.01\n", stderr=""),
            subprocess.CompletedProcess([], 0, stdout="Paket berhasil diperbarui\n", stderr=""),
            subprocess.CompletedProcess([], 0, stdout=current_version + "\n", stderr=""),
        ]
        with (
            patch.object(merger, "find_ytdlp_command", return_value=[sys.executable, "-m", "yt_dlp"]),
            patch.object(shared_tools, "run_command", side_effect=results) as run,
        ):
            self.assertEqual(merger.ensure_recent_ytdlp(), current_version)
        self.assertEqual(run.call_count, 3)
        self.assertEqual(
            run.call_args_list[1].args[0],
            [sys.executable, "-m", "pip", "install", "--upgrade", "--pre", "yt-dlp[default]"],
        )
        self.assertEqual(run.call_args_list[1].kwargs, {"timeout": 300})

    def test_display_media_name_uses_filename_only(self):
        self.assertEqual(merger.display_media_name(Path("/tmp/example/video.mp4")), "video.mp4")
        self.assertEqual(merger.display_media_name(r"C:\\Users\\me\\audio.mp3"), "audio.mp3")

    def test_format_duration_includes_hours_only_when_needed(self):
        self.assertEqual(merger.format_duration(None), "durasi tidak terbaca")
        self.assertEqual(merger.format_duration(125.2), "02:05")
        self.assertEqual(merger.format_duration(3661), "01:01:01")

    def test_build_looped_input_args_loops_matching_media_for_duration_mode(self):
        video = Path("video.mp4")
        audio = Path("audio.mp3")

        self.assertEqual(
            merger.build_looped_input_args(video, audio, "video"),
            ["-i", "video.mp4", "-stream_loop", "-1", "-i", "audio.mp3"],
        )
        self.assertEqual(
            merger.build_looped_input_args(video, audio, "audio"),
            ["-stream_loop", "-1", "-i", "video.mp4", "-i", "audio.mp3"],
        )

    def test_build_ffmpeg_command_rejects_output_directory_that_does_not_exist(self):
        app = merger.MergerApp.__new__(merger.MergerApp)
        app.output_path = FakeVar("missing-dir/output.mp4")
        app.video_files = [Path("video.mp4")]
        app.audio_files = [Path("audio.mp3")]
        app.overwrite = FakeVar(True)
        app.duration_mode = FakeVar("shortest")
        app.video_volume = FakeVar(0)
        app.audio_volume = FakeVar(100)
        app._expected_duration = lambda: 10.0

        with patch.object(merger, "find_tool", return_value="ffmpeg"), patch.object(
            Path, "is_file", return_value=True
        ):
            with self.assertRaisesRegex(ValueError, "Folder output tidak ditemukan"):
                app._build_ffmpeg_command()

    def test_build_ffmpeg_command_maps_video_and_mixed_audio(self):
        app = merger.MergerApp.__new__(merger.MergerApp)
        app.output_path = FakeVar("output.mp4")
        app.video_files = [Path("video.mp4")]
        app.audio_files = [Path("audio.mp3")]
        app.overwrite = FakeVar(False)
        app.duration_mode = FakeVar("shortest")
        app.video_volume = FakeVar(25)
        app.audio_volume = FakeVar(80)
        app._expected_duration = lambda: 12.5

        with patch.object(merger, "find_tool", return_value="ffmpeg"), patch.object(
            Path, "is_file", return_value=True
        ):
            command, expected_duration, cleanup_paths = app._build_ffmpeg_command()

        self.assertEqual(expected_duration, 12.5)
        self.assertEqual(cleanup_paths, [])
        self.assertIn("-n", command)
        self.assertIn(
            "[0:a]volume=0.25[vold];[1:a]volume=0.80[anew];"
            "[vold][anew]amix=inputs=2:duration=longest:dropout_transition=0[aout]",
            command,
        )
        self.assertEqual(command[-1], "output.mp4")

    def test_build_youtube_playlist_command_builds_video_download(self):
        command = merger.build_youtube_playlist_command(
            "yt-dlp",
            " https://www.youtube.com/playlist?list=abc ",
            Path("."),
            "video",
        )

        self.assertEqual(command[0], "yt-dlp")
        self.assertIn("--yes-playlist", command)
        self.assertIn("--merge-output-format", command)
        self.assertIn("mp4", command)
        self.assertIn("bv*+ba/b", command)
        self.assertEqual(command[-1], "https://www.youtube.com/playlist?list=abc")

    def test_build_youtube_playlist_command_accepts_python_module_and_js_runtime(self):
        command = merger.build_youtube_playlist_command(
            ["python", "-m", "yt_dlp"],
            "https://www.youtube.com/playlist?list=abc",
            Path("."),
            "video",
            js_runtime="deno",
        )

        self.assertEqual(command[:5], ["python", "-m", "yt_dlp", "--js-runtimes", "deno"])
        self.assertIn("--yes-playlist", command)

    def test_build_youtube_android_fallback_command_adds_one_client_override(self):
        command = [
            "yt-dlp",
            "--no-playlist",
            "https://www.youtube.com/watch?v=abc",
        ]

        fallback = merger.build_youtube_android_fallback_command(command)

        self.assertEqual(
            fallback[-3:],
            ["--extractor-args", "youtube:player_client=android", command[-1]],
        )
        self.assertEqual(command, [
            "yt-dlp",
            "--no-playlist",
            "https://www.youtube.com/watch?v=abc",
        ])
        self.assertEqual(
            merger.build_youtube_android_fallback_command(fallback),
            fallback,
        )

    def test_build_youtube_playlist_command_builds_audio_download(self):
        command = merger.build_youtube_playlist_command(
            "yt-dlp",
            "https://www.youtube.com/playlist?list=abc",
            Path("."),
            "audio",
        )

        self.assertIn("-x", command)
        self.assertIn("--audio-format", command)
        self.assertIn("mp3", command)
        self.assertNotIn("--merge-output-format", command)

    def test_build_youtube_playlist_command_validates_inputs(self):
        with self.assertRaisesRegex(ValueError, "URL playlist"):
            merger.build_youtube_playlist_command("yt-dlp", " ", Path("."), "video")
        with self.assertRaisesRegex(ValueError, "Format download"):
            merger.build_youtube_playlist_command(
                "yt-dlp", "https://example.test", Path("."), "invalid"
            )
        with self.assertRaisesRegex(ValueError, "Folder download"):
            merger.build_youtube_playlist_command(
                "yt-dlp", "https://example.test", Path("missing-dir"), "video"
            )
    def test_build_playlist_download_commands_uses_queued_items(self):
        app = merger.MergerApp.__new__(merger.MergerApp)
        app.download_queue_items = [
            merger.DownloadItem("Song One", "https://www.youtube.com/watch?v=one"),
            merger.DownloadItem("Song Two", "https://www.youtube.com/watch?v=two"),
        ]
        app.playlist_url = FakeVar("https://www.youtube.com/playlist?list=ignored")
        app.download_dir = FakeVar(".")
        app.download_format = FakeVar("audio")

        with patch.object(merger, "find_ytdlp_command", return_value=["python", "-m", "yt_dlp"]), patch.object(
            merger, "find_youtube_js_runtime", return_value="deno"
        ):
            commands = app._build_playlist_download_commands()

        self.assertEqual([item.title for item, _ in commands], ["Song One", "Song Two"])
        self.assertTrue(all("--no-playlist" in command for _, command in commands))
        self.assertTrue(all("--audio-format" in command for _, command in commands))

    def test_build_playlist_download_commands_downloads_playlist_when_queue_is_empty(self):
        app = merger.MergerApp.__new__(merger.MergerApp)
        app.download_queue_items = []
        app.playlist_url = FakeVar("https://www.youtube.com/playlist?list=abc")
        app.download_dir = FakeVar(".")
        app.download_format = FakeVar("video")

        with patch.object(merger, "find_ytdlp_command", return_value=["python", "-m", "yt_dlp"]), patch.object(
            merger, "find_youtube_js_runtime", return_value="deno"
        ):
            commands = app._build_playlist_download_commands()

        self.assertEqual(len(commands), 1)
        self.assertIn("--yes-playlist", commands[0][1])
        self.assertNotIn("--no-playlist", commands[0][1])
        self.assertEqual(commands[0][1][:5], ["python", "-m", "yt_dlp", "--js-runtimes", "deno"])

    def test_build_playlist_download_commands_explains_missing_javascript_runtime(self):
        app = merger.MergerApp.__new__(merger.MergerApp)
        app.download_queue_items = []
        app.playlist_url = FakeVar("https://www.youtube.com/playlist?list=abc")
        app.download_dir = FakeVar(".")
        app.download_format = FakeVar("video")

        with patch.object(merger, "find_ytdlp_command", return_value=["yt-dlp"]), patch.object(
            merger, "find_youtube_js_runtime", return_value=None
        ):
            with self.assertRaisesRegex(ValueError, r"memerlukan Deno 2\.3\+ atau Node\.js 22\+"):
                app._build_playlist_download_commands()

    def test_parse_youtube_playlist_items_returns_individual_entries(self):
        items = merger.parse_youtube_playlist_items(
            '{"entries":[{"title":"Song One","id":"abc"},{"title":"Song Two","webpage_url":"https://youtu.be/def"}]}'
        )

        self.assertEqual(items[0], merger.DownloadItem("Song One", "https://www.youtube.com/watch?v=abc"))
        self.assertEqual(items[1], merger.DownloadItem("Song Two", "https://youtu.be/def"))

    def test_error_log_backup_directory_is_next_to_application(self):
        self.assertEqual(
            merger.error_log_backup_directory(),
            Path(merger.__file__).resolve().parent / "logs",
        )

    def test_backup_error_log_writes_recent_messages_to_unique_file(self):
        with TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            log_lines = [f"log-{index}" for index in range(600)]
            backup = merger.backup_error_log(log_lines, directory=directory)

            self.assertTrue(backup.is_file())
            self.assertEqual(backup.parent, directory)
            content = backup.read_text(encoding="utf-8")
            self.assertIn("log-0", content)
            self.assertIn("log-599", content)

    def test_openai_api_key_is_never_returned_in_application_state(self):
        app = merger.WebMergerApp("production")
        app.openai_api_key = "sk-private-test-secret"
        state = app.state()
        self.assertTrue(state["short_video"]["api_key_configured"])
        self.assertNotIn("sk-private-test-secret", repr(state))
        self.assertNotIn("openai_api_key", state["short_video"])

    def test_web_failure_saves_a_log_backup(self):
        app = merger.WebMergerApp.__new__(merger.WebMergerApp)
        app.lock = Lock()
        app.logs = ["download started"]
        app.status = "running"

        with patch.object(merger, "backup_error_log", return_value=Path("error.log")) as backup:
            app._fail("HTTP Error 403")

        backup.assert_called_once_with(["download started", "HTTP Error 403"])
        self.assertIn("Backup log error disimpan: error.log", app.logs)
        self.assertIn("Proses gagal", app.status)

    def test_pywebview_api_does_not_store_window_reference(self):
        api = merger.PyWebViewApi()

        self.assertNotIn("window", vars(api))

    def test_web_assets_are_loaded_from_static_files(self):
        from atk.web.assets import load_asset

        self.assertEqual(merger.WEB_INDEX_HTML, load_asset("index.html"))
        self.assertEqual(merger.WEB_APP_JS, load_asset("app.js"))
        self.assertIn('/static/style.css', merger.WEB_INDEX_HTML)
        self.assertIn('onclick="copyLog()"', merger.WEB_INDEX_HTML)
        self.assertIn("async function copyLog()", merger.WEB_APP_JS)
        self.assertIn('data-tab="shorts"', merger.WEB_INDEX_HTML)
        self.assertIn("async function analyzeShortVideo()", merger.WEB_APP_JS)
        self.assertIn("short-candidate", merger.load_asset("style.css"))

    def test_pair_output_paths_use_video_names_and_avoid_collisions(self):
        pairs = [
            merger.MediaPair(Path("first.mp4"), Path("music.mp3")),
            merger.MediaPair(Path("first.mp4"), Path("music.mp3")),
        ]

        outputs = merger.pair_output_paths(pairs, Path("output"))

        self.assertEqual(outputs, [
            Path("output/first_gabung_audio.mp4"),
            Path("output/first_gabung_audio_2.mp4"),
        ])

    def test_build_pair_ffmpeg_command_keeps_video_stream_copy_and_loops_audio(self):
        pair = merger.MediaPair(Path("video.mp4"), Path("audio.mp3"))

        with patch("atk.media.pairing.expected_pair_duration", return_value=42.0):
            command, duration = merger.build_pair_ffmpeg_command(
                "ffmpeg", pair, Path("output.mp4"), "video", 0, 100, True
            )

        self.assertEqual(duration, 42.0)
        self.assertEqual(command[:6], ["ffmpeg", "-y", "-i", "video.mp4", "-stream_loop", "-1"])
        self.assertIn("-c:v", command)
        self.assertEqual(command[command.index("-c:v") + 1], "copy")
        self.assertEqual(command[-1], "output.mp4")

    def test_pairing_dropdown_is_not_rebuilt_while_open(self):
        self.assertIn(
            "document.activeElement?.matches('#pairs select')",
            merger.WEB_APP_JS,
        )

    def test_web_pairing_by_order_allows_audio_reuse(self):
        app = merger.WebMergerApp("production")
        app.video_files = [Path("one.mp4"), Path("two.mp4"), Path("three.mp4")]
        app.audio_files = [Path("music.mp3"), Path("voice.mp3")]

        app.pair_by_order()
        app.set_pair(2, "music.mp3")

        self.assertEqual(
            app.media_pairs,
            [
                merger.MediaPair(Path("one.mp4"), Path("music.mp3")),
                merger.MediaPair(Path("two.mp4"), Path("voice.mp3")),
                merger.MediaPair(Path("three.mp4"), Path("music.mp3")),
            ],
        )
