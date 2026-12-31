"""OpenAI-backed YouTube moment analysis and local clip export."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from atk.tools import find_ytdlp_command, find_youtube_js_runtime

MAX_VIDEO_SECONDS = 2 * 60 * 60
SEGMENT_SECONDS = 10 * 60
SEGMENT_OVERLAP_SECONDS = 20
OPENAI_MODEL = "gpt-6.3-astra"
GEMINI_MODEL = "gemini-helium"
GEMINI_MODELS = {"gemini-helium", "gemini-4-neon", "gemini-4-carbon"}


def validate_youtube_url(url: str) -> str:
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not (host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")):
        raise ValueError("Masukkan URL video YouTube yang valid.")
    if parsed.path == "/playlist":
        raise ValueError("Tempel link video, bukan link playlist.")
    is_short_link = host == "youtu.be" and bool(parsed.path.strip("/"))
    is_video_path = parsed.path.startswith(("/shorts/", "/live/", "/embed/"))
    is_watch_link = parsed.path == "/watch" and bool(parse_qs(parsed.query).get("v"))
    if not (is_short_link or is_video_path or is_watch_link):
        raise ValueError("URL harus mengarah ke satu video YouTube.")
    return cleaned


def parse_candidates(raw: str, offset: float, segment_duration: float) -> list[dict[str, Any]]:
    text = raw.strip()
    fence = chr(96) * 3
    if text.startswith(fence):
        text = text.removeprefix(fence).removesuffix(fence).strip()
        if text.lower().startswith("json"):
            text = text[4:].lstrip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("Penyedia AI mengembalikan hasil analisis dengan format yang tidak valid.") from exc
    entries = payload.get("candidates", []) if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        raise ValueError("Daftar kandidat momen dari penyedia AI tidak valid.")
    candidates: list[dict[str, Any]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item["start_seconds"])
            end = float(item["end_seconds"])
            score = int(item.get("score", 50))
        except (KeyError, TypeError, ValueError):
            continue
        if start < 0 or end <= start or end > segment_duration + 2:
            continue
        if end - start < 10 or end - start > 90:
            continue
        title = str(item.get("title", "Momen menarik")).strip()[:120] or "Momen menarik"
        reason = str(item.get("reason", "")).strip()[:400]
        matched = item.get("keywords_matched", [])
        if not isinstance(matched, list):
            matched = []
        candidates.append({
            "id": uuid.uuid4().hex[:12],
            "start_seconds": round(offset + start, 2),
            "end_seconds": round(offset + end, 2),
            "title": title,
            "reason": reason,
            "keywords_matched": [str(word)[:80] for word in matched[:10]],
            "score": max(0, min(100, score)),
        })
    return candidates


def _run(command: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    startupinfo = None
    if hasattr(subprocess, "STARTUPINFO"):
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return subprocess.run(
        command,
        text=True,
        capture_output=True,
        check=False,
        startupinfo=startupinfo,
        timeout=timeout,
    )


class OpenAIShortsService:
    def __init__(self, api_key: str, progress: Callable[[str], None] | None = None) -> None:
        if not api_key.strip():
            raise ValueError("Masukkan API key OpenAI di tab Video Pendek.")
        self.api_key = api_key.strip()
        self.progress = progress or (lambda _message: None)
        self.work_dir: str | None = None

    def analyze(self, url: str, clip_count: int, keywords: list[str]) -> dict[str, Any]:
        url = validate_youtube_url(url)
        if not 1 <= clip_count <= 20:
            raise ValueError("Jumlah klip harus antara 1 sampai 20.")
        keywords = [word.strip()[:80] for word in keywords if word.strip()][:20]
        self.progress("Memeriksa API key OpenAI...")
        self._validate_api_key()
        self.progress("Memeriksa metadata dan durasi video...")
        ytdlp = find_ytdlp_command()
        if not ytdlp:
            raise RuntimeError("yt-dlp belum terpasang.")
        runtime = find_youtube_js_runtime()
        metadata_command = [*ytdlp]
        if runtime:
            metadata_command += ["--js-runtimes", runtime]
        metadata_command += ["--no-warnings", "--no-playlist", "--skip-download", "--dump-single-json", url]
        metadata_result = _run(metadata_command, timeout=120)
        if metadata_result.returncode != 0:
            raise RuntimeError(_clean_error(metadata_result.stderr or metadata_result.stdout))
        try:
            metadata = json.loads(metadata_result.stdout)
            duration = float(metadata.get("duration", 0))
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            raise RuntimeError("Metadata video YouTube tidak bisa dibaca.") from exc
        if duration <= 0:
            raise RuntimeError("Durasi video tidak bisa dibaca.")
        if duration > MAX_VIDEO_SECONDS:
            raise ValueError("Durasi video maksimal 2 jam untuk analisis.")
        title = str(metadata.get("title") or "video-youtube")[:160]
        work_dir = Path(tempfile.mkdtemp(prefix="atk-shorts-"))
        self.work_dir = str(work_dir)
        source_template = str(work_dir / "source.%(ext)s")
        self.progress("Mengunduh sumber video 360p...")
        download_command = [*ytdlp]
        if runtime:
            download_command += ["--js-runtimes", runtime]
        download_command += [
            "--no-warnings", "--no-playlist", "--format",
            "bv*[height<=360]+ba/b[height<=360]/best[height<=360]",
            "--merge-output-format", "mp4", "--output", source_template, url,
        ]
        download_result = _run(download_command, timeout=max(600, min(3600, int(duration * 3))))
        if download_result.returncode != 0:
            raise RuntimeError(_clean_error(download_result.stderr or download_result.stdout))
        sources = [path for path in work_dir.glob("source.*") if path.is_file()]
        if not sources:
            raise RuntimeError("yt-dlp selesai tetapi file video tidak ditemukan.")
        source_path = sources[0]
        candidates: list[dict[str, Any]] = []
        segment_starts = list(range(0, max(1, int(duration)), SEGMENT_SECONDS - SEGMENT_OVERLAP_SECONDS))
        total_segments = len(segment_starts)
        for index, start in enumerate(segment_starts, start=1):
            segment_duration = min(SEGMENT_SECONDS, duration - start)
            if segment_duration <= 0:
                continue
            segment_path = work_dir / f"analysis-{index:03d}.mp4"
            self.progress(f"Menyiapkan segmen {index}/{total_segments} untuk analisis...")
            encode = _run([
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-ss", str(start), "-i", str(source_path), "-t", str(segment_duration),
                "-vf", "scale='min(640,iw)':-2",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "31",
                "-c:a", "aac", "-b:a", "48k", "-ac", "1", "-ar", "16000",
                "-movflags", "+faststart", str(segment_path),
            ], timeout=max(180, int(segment_duration * 2)))
            if encode.returncode != 0 or not segment_path.is_file():
                raise RuntimeError("Gagal menyiapkan video analisis FFmpeg: " + _clean_error(encode.stderr))
            self.progress(f"Menganalisis segmen {index}/{total_segments} dengan OpenAI...")
            candidates.extend(self._analyze_segment(segment_path, start, segment_duration, keywords))
            segment_path.unlink(missing_ok=True)
        ranked = sorted(candidates, key=lambda item: item["score"], reverse=True)
        selected: list[dict[str, Any]] = []
        for candidate in ranked:
            overlaps = any(
                candidate["start_seconds"] < existing["end_seconds"]
                and candidate["end_seconds"] > existing["start_seconds"]
                for existing in selected
            )
            if not overlaps:
                candidate["id"] = f"clip-{len(selected) + 1}"
                selected.append(candidate)
                if len(selected) >= clip_count:
                    break
        if not selected:
            raise RuntimeError("OpenAI tidak menemukan kandidat klip yang valid.")
        return {
            "title": title,
            "duration": duration,
            "source_path": str(source_path),
            "work_dir": str(work_dir),
            "candidates": selected,
        }

    def _validate_api_key(self) -> None:
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError("Paket openai belum terpasang. Jalankan pip install -r requirements.txt.") from exc
        try:
            OpenAI(api_key=self.api_key, timeout=60, max_retries=1).models.retrieve(OPENAI_MODEL)
        except Exception as exc:
            raise RuntimeError("API key atau akses model OpenAI tidak valid: " + _clean_error(str(exc))) from exc

    def _analyze_segment(
        self, segment_path: Path, offset: float, duration: float, keywords: list[str]
    ) -> list[dict[str, Any]]:
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError("Paket openai belum terpasang. Jalankan pip install -r requirements.txt.") from exc
        client = OpenAI(api_key=self.api_key, timeout=900, max_retries=2)
        uploaded = None
        try:
            with segment_path.open("rb") as file:
                uploaded = client.files.create(
                    file=file,
                    purpose="user_data",
                    expires_after={"anchor": "created_at", "seconds": 3600},
                )
            keyword_text = ", ".join(keywords) if keywords else "(tidak ada; pilih momen menarik secara umum)"
            prompt = (
                f"Analisis segmen video sepanjang {duration:.1f} detik. Kata kunci prioritas: {keyword_text}. "
                "Temukan maksimal 3 momen yang cocok dijadikan video pendek untuk audiens campuran: "
                "podcast, wawancara, gameplay, dan tutorial. Cari pembuka yang menarik, reaksi, humor, "
                "insight, aksi penting, atau hasil yang jelas. Setiap klip harus punya konteks utuh, "
                "mulai dan selesai secara natural, berdurasi 15 sampai 60 detik. Prioritaskan momen yang "
                "berkaitan dengan kata kunci; jangan mengarang kata kunci atau kejadian. Nilai score 0-100 "
                "sebagai perkiraan daya tarik, bukan jaminan viral. Waktu start_seconds/end_seconds harus "
                "lokal terhadap segmen ini. Balas hanya JSON: {candidates:[{start_seconds,end_seconds,title,"
                "reason,keywords_matched,score}]}. Jangan masukkan kandidat di luar segmen."
            )
            response = client.responses.create(
                model=OPENAI_MODEL,
                tools=[{"type": "video_read", "execution": "server"}],
                input=[{
                    "role": "user",
                    "content": [
                        {"type": "input_video_reference", "execution": "server", "file_id": uploaded.id},
                        {"type": "input_text", "text": prompt},
                    ],
                }],
            )
            return parse_candidates(str(getattr(response, "output_text", "") or ""), offset, duration)
        finally:
            if uploaded is not None:
                try:
                    client.files.delete(uploaded.id)
                except Exception:
                    pass


class GeminiShortsService:
    """Analyze public YouTube videos through Gemini's direct URL video input."""

    def __init__(self, api_key: str, progress: Callable[[str], None] | None = None, model: str = GEMINI_MODEL) -> None:
        if not api_key.strip():
            raise ValueError("Masukkan API key Gemini di tab Video Pendek.")
        if model not in GEMINI_MODELS:
            raise ValueError("Pilih model Gemini yang tersedia di daftar aplikasi.")
        self.api_key = api_key.strip()
        self.progress = progress or (lambda _message: None)
        self.model = model
        self.work_dir: str | None = None

    def analyze(self, url: str, clip_count: int, keywords: list[str]) -> dict[str, Any]:
        url = validate_youtube_url(url)
        if not 1 <= clip_count <= 20:
            raise ValueError("Jumlah klip harus antara 1 sampai 20.")
        keywords = [word.strip()[:80] for word in keywords if word.strip()][:20]
        self.progress("Memeriksa metadata dan durasi video...")
        ytdlp = find_ytdlp_command()
        if not ytdlp:
            raise RuntimeError("yt-dlp belum terpasang.")
        runtime = find_youtube_js_runtime()
        metadata_command = [*ytdlp]
        if runtime:
            metadata_command += ["--js-runtimes", runtime]
        metadata_command += ["--no-warnings", "--no-playlist", "--skip-download", "--dump-single-json", url]
        metadata_result = _run(metadata_command, timeout=120)
        if metadata_result.returncode != 0:
            raise RuntimeError(_clean_error(metadata_result.stderr or metadata_result.stdout))
        try:
            metadata = json.loads(metadata_result.stdout)
            duration = float(metadata.get("duration", 0))
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            raise RuntimeError("Metadata video YouTube tidak bisa dibaca.") from exc
        if duration <= 0:
            raise RuntimeError("Durasi video tidak bisa dibaca.")
        if duration > MAX_VIDEO_SECONDS:
            raise ValueError("Durasi video maksimal 2 jam untuk analisis.")
        title = str(metadata.get("title") or "video-youtube")[:160]
        self.progress("Menganalisis URL video publik dengan Gemini...")
        keyword_text = ", ".join(keywords) if keywords else "(tidak ada; pilih momen menarik secara umum)"
        prompt = (
            f'Analisis seluruh video "{title}" berdurasi {duration:.1f} detik. Kata kunci prioritas: {keyword_text}. '
            f"Pilih maksimal {clip_count} momen menarik untuk video pendek bagi audiens campuran (podcast, wawancara, "
            "gameplay, tutorial). Cari pembuka kuat, reaksi, humor, insight, aksi penting, atau hasil jelas. "
            "Setiap rentang harus punya konteks utuh, mulai dan selesai natural, berdurasi 15 sampai 60 detik. "
            "Prioritaskan kata kunci yang benar-benar terdengar/terlihat; jangan mengarang kejadian. Skor 0-100 "
            "adalah perkiraan daya tarik, bukan jaminan viral. Timestamp start_seconds/end_seconds harus relatif "
            "terhadap awal video. Balas hanya JSON {candidates:[{start_seconds,end_seconds,title,reason,"
            "keywords_matched,score}]}. Pastikan timestamp kandidat berada di dalam video."
        )
        try:
            from google import genai
        except ImportError as exc:
            raise RuntimeError("Paket google-genai belum terpasang. Jalankan pip install -r requirements.txt.") from exc
        try:
            client = genai.Client(api_key=self.api_key, http_options={"timeout": 900_000})
            response = client.interactions.create(
                model=self.model,
                input=[{"type": "video", "uri": url}, {"type": "text", "text": prompt}],
            )
        except Exception as exc:
            raise RuntimeError("Analisis Gemini gagal: " + _clean_error(str(exc))) from exc
        candidates = parse_candidates(str(getattr(response, "output_text", "") or ""), 0, duration)
        ranked = sorted(candidates, key=lambda item: item["score"], reverse=True)
        selected: list[dict[str, Any]] = []
        for candidate in ranked:
            if not any(candidate["start_seconds"] < item["end_seconds"] and candidate["end_seconds"] > item["start_seconds"] for item in selected):
                candidate["id"] = f"clip-{len(selected) + 1}"
                selected.append(candidate)
                if len(selected) >= clip_count:
                    break
        if not selected:
            raise RuntimeError("Gemini tidak menemukan kandidat klip yang valid.")
        work_dir = Path(tempfile.mkdtemp(prefix="atk-shorts-"))
        self.work_dir = str(work_dir)
        source_template = str(work_dir / "source.%(ext)s")
        self.progress("Mengunduh sumber video 360p untuk pratinjau dan ekspor...")
        download_command = [*ytdlp]
        if runtime:
            download_command += ["--js-runtimes", runtime]
        download_command += ["--no-warnings", "--no-playlist", "--format", "bv*[height<=360]+ba/b[height<=360]/best[height<=360]", "--merge-output-format", "mp4", "--output", source_template, url]
        download_result = _run(download_command, timeout=max(600, min(3600, int(duration * 3))))
        if download_result.returncode != 0:
            raise RuntimeError(_clean_error(download_result.stderr or download_result.stdout))
        sources = [path for path in work_dir.glob("source.*") if path.is_file()]
        if not sources:
            raise RuntimeError("yt-dlp selesai tetapi file video tidak ditemukan.")
        return {"title": title, "duration": duration, "source_path": str(sources[0]), "work_dir": str(work_dir), "candidates": selected}



def export_short_clips(
    source_path: str,
    candidates: list[dict[str, Any]],
    selected_ids: list[str],
    output_dir: str,
) -> list[str]:
    selected_ids_set = set(selected_ids)
    selected = [item for item in candidates if item.get("id") in selected_ids_set]
    if not selected:
        raise ValueError("Pilih minimal satu kandidat untuk diekspor.")
    source = Path(source_path)
    if not source.is_file():
        raise ValueError("File sumber video tidak ditemukan. Jalankan analisis ulang.")
    destination = Path(output_dir).expanduser()
    try:
        destination.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"Folder output tidak bisa dibuat: {exc}") from exc
    if not destination.is_dir():
        raise ValueError("Folder output tidak ditemukan.")
    exported: list[str] = []
    for item in selected:
        start = float(item["start_seconds"])
        duration = float(item["end_seconds"]) - start
        if start < 0 or duration <= 0 or duration > 90:
            raise ValueError("Rentang waktu kandidat tidak valid.")
        slug = re.sub(r"[^A-Za-z0-9_-]+", "-", str(item.get("title", "momen"))).strip("-")[:60] or "momen"
        filename = f"klip-{int(start // 60):02d}m{int(start % 60):02d}s-{slug}.mp4"
        output = destination / filename
        result = _run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-n",
            "-ss", f"{start:.2f}", "-i", str(source), "-t", f"{duration:.2f}",
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920",
            "-c:v", "libx264", "-preset", "fast", "-crf", "21",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
            str(output),
        ], timeout=max(180, int(duration * 10)))
        if result.returncode != 0:
            raise RuntimeError("Gagal mengekspor klip: " + _clean_error(result.stderr or result.stdout))
        exported.append(str(output))
    return exported


def cleanup_work_directory(work_dir: str | None) -> None:
    if work_dir:
        import shutil
        shutil.rmtree(work_dir, ignore_errors=True)


def _clean_error(message: str) -> str:
    cleaned = re.sub(r"sk-[A-Za-z0-9_-]{12,}", "[API key disembunyikan]", str(message))
    cleaned = re.sub(r"AIza[A-Za-z0-9_-]{20,}", "[API key disembunyikan]", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[-1200:] or "Tidak ada detail error."
