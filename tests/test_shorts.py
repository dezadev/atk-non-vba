from pathlib import Path
from io import BytesIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import sys

from atk import shorts
import video_audio_merger as merger


class ShortsTests(TestCase):
    def test_validate_youtube_url_allows_video_and_rejects_playlist_or_other_hosts(self):
        self.assertEqual(
            shorts.validate_youtube_url(" https://www.youtube.com/watch?v=abc "),
            "https://www.youtube.com/watch?v=abc",
        )
        with self.assertRaisesRegex(ValueError, "bukan link playlist"):
            shorts.validate_youtube_url("https://www.youtube.com/playlist?list=abc")
        with self.assertRaisesRegex(ValueError, "URL video YouTube"):
            shorts.validate_youtube_url("https://youtube.com.evil.test/watch?v=abc")
        with self.assertRaisesRegex(ValueError, "satu video"):
            shorts.validate_youtube_url("https://www.youtube.com/")

    def test_parse_candidates_offsets_times_and_skips_invalid_ranges(self):
        raw = """
        {"candidates":[
          {"start_seconds":20,"end_seconds":55,"title":"Momen lucu","reason":"Reaksi spontan","keywords_matched":["reaksi"],"score":88},
          {"start_seconds":610,"end_seconds":700,"title":"Di luar segmen","score":90},
          {"start_seconds":50,"end_seconds":52,"title":"Terlalu pendek","score":80}
        ]}
        """
        result = shorts.parse_candidates(raw, offset=600, segment_duration=600)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["start_seconds"], 620)
        self.assertEqual(result[0]["end_seconds"], 655)
        self.assertEqual(result[0]["score"], 88)

    def test_parse_candidates_accepts_json_fence(self):
        result = shorts.parse_candidates(
            "```json\n{\"candidates\":[{\"start_seconds\":5,\"end_seconds\":25}]}\n```",
            0,
            600,
        )
        self.assertEqual(len(result), 1)

    def test_openai_segment_upload_uses_video_read_and_deletes_temporary_remote_file(self):
        calls = {}
        class FakeFiles:
            def create(self, **kwargs):
                calls["upload"] = kwargs
                return SimpleNamespace(id="file-test")
            def delete(self, file_id):
                calls["deleted"] = file_id
        class FakeResponses:
            def create(self, **kwargs):
                calls["response"] = kwargs
                return SimpleNamespace(output_text='{"candidates":[{"start_seconds":20,"end_seconds":45,"title":"Good moment","score":91}]}')
        class FakeOpenAI:
            def __init__(self, **kwargs):
                calls["client"] = kwargs
                self.files = FakeFiles()
                self.responses = FakeResponses()
        fake_module = SimpleNamespace(OpenAI=FakeOpenAI)
        with TemporaryDirectory() as temp:
            segment = Path(temp) / "segment.mp4"
            segment.write_bytes(b"fake video")
            with patch.dict(sys.modules, {"openai": fake_module}):
                found = shorts.OpenAIShortsService("sk-test-key")._analyze_segment(segment, 600, 600, ["lucu"])
        self.assertEqual(found[0]["start_seconds"], 620)
        self.assertEqual(calls["deleted"], "file-test")
        self.assertEqual(calls["upload"]["purpose"], "user_data")
        self.assertEqual(calls["response"]["tools"], [{"type": "video_read", "execution": "server"}])
        self.assertEqual(calls["client"]["api_key"], "sk-test-key")
        self.assertNotIn("sk-test-key", repr(calls["response"]))

    def test_export_short_clips_builds_vertical_ffmpeg_command(self):
        candidate = {
            "id": "clip-1", "start_seconds": 12, "end_seconds": 42,
            "title": "Gameplay lucu!", "score": 90, "reason": "Reaksi",
            "keywords_matched": [],
        }
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.mp4"
            source.write_bytes(b"video")
            with patch.object(shorts, "_run", return_value=SimpleNamespace(returncode=0, stderr="", stdout="")) as run:
                output = shorts.export_short_clips(str(source), [candidate], ["clip-1"], str(root))
        self.assertEqual(len(output), 1)
        command = run.call_args.args[0]
        self.assertTrue(any("crop=1080:1920" in argument for argument in command))
        self.assertIn("libx264", command)
        self.assertEqual(run.call_args.kwargs["timeout"], 300)


    def test_analyze_downloads_video_in_overlapping_segments_and_ranks_candidates(self):
        calls = []
        def fake_run(command, timeout):
            calls.append(command)
            if "--dump-single-json" in command:
                return SimpleNamespace(returncode=0, stdout='{"title":"Long Test","duration":610}', stderr="")
            if "--output" in command:
                template = command[command.index("--output") + 1]
                source = Path(template.replace("%(ext)s", "mp4"))
                source.write_bytes(b"source")
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            segment = Path(command[-1])
            segment.write_bytes(b"segment")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        candidate_sets = [
            [{"id":"a","start_seconds":100,"end_seconds":130,"score":70,"title":"first","reason":"","keywords_matched":[]}],
            [{"id":"b","start_seconds":585,"end_seconds":605,"score":90,"title":"second","reason":"","keywords_matched":[]}],
        ]
        with (
            patch.object(shorts, "find_ytdlp_command", return_value=["yt-dlp"]),
            patch.object(shorts, "find_youtube_js_runtime", return_value="deno"),
            patch.object(shorts, "_run", side_effect=fake_run),
            patch.object(shorts.OpenAIShortsService, "_validate_api_key"),
            patch.object(shorts.OpenAIShortsService, "_analyze_segment", side_effect=candidate_sets) as analyze_segment,
        ):
            result = shorts.OpenAIShortsService("sk-test").analyze(
                "https://youtu.be/abc", 2, ["reaction"]
            )
        self.assertEqual(result["title"], "Long Test")
        self.assertEqual(len(result["candidates"]), 2)
        self.assertEqual(result["candidates"][0]["title"], "second")
        self.assertEqual(result["candidates"][0]["start_seconds"], 585)
        self.assertEqual(analyze_segment.call_count, 2)
        shorts.cleanup_work_directory(result["work_dir"])

    def test_short_source_supports_http_byte_ranges_for_preview(self):
        with TemporaryDirectory() as temp:
            source = Path(temp) / "source.mp4"
            source.write_bytes(b"0123456789")
            handler = merger.LocalWebHandler.__new__(merger.LocalWebHandler)
            handler.app_state = SimpleNamespace(short_source_path=str(source))
            handler.headers = {"Range": "bytes=2-5"}
            handler.wfile = BytesIO()
            responses = []
            headers = []
            handler.send_response = lambda code: responses.append(code)
            handler.send_header = lambda name, value: headers.append((name, value))
            handler.end_headers = lambda: None
            handler._send_short_source()
        self.assertEqual(responses, [206])
        self.assertIn(("Content-Range", "bytes 2-5/10"), headers)
        self.assertEqual(handler.wfile.getvalue(), b"2345")

    def test_export_short_clips_requires_selected_candidate(self):
        with self.assertRaisesRegex(ValueError, "Pilih minimal satu"):
            shorts.export_short_clips("missing.mp4", [], [], ".")

    def test_gemini_analyzes_public_youtube_uri_and_downloads_local_preview_source(self):
        calls = {}
        class FakeInteractions:
            def create(self, **kwargs):
                calls["interaction"] = kwargs
                return SimpleNamespace(output_text='{"candidates":[{"start_seconds":80,"end_seconds":120,"title":"Moment","score":88}]}')
        class FakeClient:
            def __init__(self, **kwargs):
                calls["client"] = kwargs
                self.interactions = FakeInteractions()
        fake_genai = SimpleNamespace(Client=FakeClient)
        def fake_run(command, timeout):
            if "--dump-single-json" in command:
                return SimpleNamespace(returncode=0, stdout='{"title":"Public test","duration":7200}', stderr="")
            template = command[command.index("--output") + 1]
            Path(template.replace("%(ext)s", "mp4")).write_bytes(b"source")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        with (
            patch.dict(sys.modules, {"google": SimpleNamespace(genai=fake_genai)}),
            patch.object(shorts, "find_ytdlp_command", return_value=["yt-dlp"]),
            patch.object(shorts, "find_youtube_js_runtime", return_value=None),
            patch.object(shorts, "_run", side_effect=fake_run),
        ):
            result = shorts.GeminiShortsService("AIza-test-key", model="gemini-4-neon").analyze("https://youtu.be/abc", 1, ["reaction"])
        self.assertEqual(result["candidates"][0]["start_seconds"], 80)
        self.assertEqual(calls["client"]["api_key"], "AIza-test-key")
        self.assertEqual(calls["interaction"]["model"], "gemini-4-neon")
        self.assertEqual(calls["interaction"]["input"][0], {"type": "video", "uri": "https://youtu.be/abc"})
        self.assertNotIn("AIza-test-key", repr(calls["interaction"]))
        shorts.cleanup_work_directory(result["work_dir"])

    def test_gemini_rejects_unlisted_model(self):
        with self.assertRaisesRegex(ValueError, "model Gemini"):
            shorts.GeminiShortsService("AIza-test-key", model="not-a-gemini-model")


if __name__ == "__main__":
    import unittest
    unittest.main()
