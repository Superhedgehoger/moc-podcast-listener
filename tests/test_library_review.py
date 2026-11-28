"""Round-trip checks for the searchable transcript and review artifacts."""
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from knowledge_base import KNOWLEDGE_INDEX_FILENAME, load_knowledge_index, rebuild_knowledge_index, search_knowledge
from moc_podcast import library_index
from moc_podcast.review import render_review


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class LibraryReviewTests(unittest.TestCase):
    def test_incremental_index_rebuild_short_terms_and_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for name, text in (("first", "这是一次胶片修复实验"), ("second", "节目介绍空间音频")):
                write_json(root / "资料" / name / "metadata.json", {"episode": {"title": name}})
                source = root / "转录稿" / f"{name}_转录稿.txt"
                source.parent.mkdir(exist_ok=True)
                source.write_text(text, encoding="utf-8")

            def ids(query):
                rows = load_knowledge_index(root / "资料" / KNOWLEDGE_INDEX_FILENAME)
                return [result["id"] for result in search_knowledge(rows, query=query, output_dir=root)]

            rebuild_knowledge_index(root, bootstrap=False)
            self.assertEqual(ids("胶片修复"), ["first"])
            self.assertEqual(ids("片"), ["first"])
            self.assertEqual(ids("胶片 实验"), ["first"])
            first = root / "转录稿" / "first_转录稿.txt"
            first.write_text("更正后的光盘修复", encoding="utf-8")
            with patch.object(library_index, "transcript_text", wraps=library_index.transcript_text) as read:
                rebuild_knowledge_index(root, bootstrap=False, changed_episode="first")
                if (root / "资料" / library_index.INDEX_NAME).is_file() and read.called:
                    read.assert_called_once_with(first)
            self.assertEqual(ids("胶片"), [])
            self.assertEqual(ids("光盘 修复"), ["first"])
            with patch.object(library_index, "search", side_effect=sqlite3.OperationalError("no fts5")):
                self.assertEqual(ids("音频"), ["second"])
            cache = root / "资料" / library_index.INDEX_NAME
            cache.unlink(missing_ok=True)
            self.assertEqual(ids("光盘"), ["first"])

    def test_review_uses_only_aligned_timeline_and_keeps_originals(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            episode = root / "资料" / "single"
            episode.mkdir(parents=True)
            transcript = episode / "原稿.txt"
            notes = episode / "个人笔记.md"
            audio = root / "同一集 音频.wav"
            pages = root / "review"
            transcript.write_text("原文字句", encoding="utf-8")
            notes.write_text("保留个人笔记", encoding="utf-8")
            audio.write_bytes(b"example")
            metadata = episode / "metadata.json"
            segments = episode / "segments.json"
            target = root / "result.json"
            write_json(metadata, {"episode": {"title": "<script>转录</script>", "url": "https://example.com/podcast"}})
            write_json(segments, [{"start": 1.25, "end": 2.0, "text": "<script>摘录</script>", "speaker": "SPEAKER_01"},
                                  {"start": 2, "end": 3, "text": "说话人未知"}])
            result = {"mode": "transcribe", "episode_dir": str(episode), "transcript_path": str(transcript),
                      "metadata_path": str(metadata), "segments_path": str(segments), "audio_path": str(audio),
                      "personal_notes_path": str(notes), "timestamp_aligned": True}
            write_json(target, result)
            before = [hashlib.sha256(path.read_bytes()).hexdigest() for path in (transcript, notes, segments)]
            manifest = render_review(target, output_dir=pages)
            self.assertTrue(manifest["timestamp_navigation"])
            html = Path(manifest["html_path"]).read_text(encoding="utf-8")
            self.assertIn('data-time="1.250"', html)
            self.assertIn("%20", html)
            self.assertIn("&lt;script&gt;摘录&lt;/script&gt;", html)
            self.assertNotIn("<script>摘录", html)
            reading = Path(manifest["reading_path"]).read_text(encoding="utf-8")
            self.assertIn("匿名说话人 SPEAKER_01", reading)
            self.assertIn("说话人未确认", reading)
            result["transcription_source_kind"] = "cross_platform_manual"
            write_json(target, result)
            command = subprocess.run([sys.executable, "-m", "moc_podcast.cli", "review", str(target),
                                      "--output-dir", str(pages)], check=True, capture_output=True, text=True)
            manifest = json.loads(command.stdout)
            self.assertFalse(manifest["timestamp_navigation"])
            html = Path(manifest["html_path"]).read_text(encoding="utf-8")
            self.assertNotIn("data-time", html)
            self.assertIn("段落 1", html)
            self.assertEqual(before, [hashlib.sha256(path.read_bytes()).hexdigest() for path in (transcript, notes, segments)])
            result["source_hashes"] = {"transcript": "stale"}
            write_json(target, result)
            with self.assertRaisesRegex(ValueError, "evidence changed"):
                render_review(target, output_dir=pages)


if __name__ == "__main__":
    unittest.main()
