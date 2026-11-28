"""Offline coverage for the 5.0 entry points and transcript decisions."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import test_platform_parsing as platform
from moc_podcast.asr import language_hint, sentence_segments
from moc_podcast.evidence import paragraph_segments
from moc_podcast.transcripts import matching_video, parse_ttml, same_episode_audio, score_transcript, show_notes_tracks

ROOT = Path(__file__).resolve().parents[1]


class CoreReleaseTests(unittest.TestCase):
    def test_ttml_preserves_explicit_timing_and_untimed_text(self):
        document = '<tt xmlns="urn:test"><body><p begin="250ms" dur="2s">First <span>sentence.</span></p><p begin="3s" end="4s">Second.</p></body></tt>'
        text, segments = parse_ttml(document)
        self.assertEqual(text, "First sentence.\nSecond.")
        self.assertEqual([row["end"] for row in segments], [2.25, 4.0])
        self.assertEqual(parse_ttml(document.replace(' end="4s"', "")), (text, []))
        with self.assertRaises(ValueError):
            parse_ttml('<!DOCTYPE tt [<!ENTITY s "hello">]><tt>&s;</tt>')

    def test_episode_match_rejects_slice_and_unknown_publisher(self):
        episode = dict(title="Evidence and Podcasts", show_title="Example Show", duration_minutes=48, pub_date="20260801")
        candidate = dict(title=episode["title"], channel=episode["show_title"], duration=2890, upload_date="20260802")
        self.assertTrue(matching_video(episode, candidate))
        for changed in (dict(duration=300), dict(channel="Clips"), dict(upload_date="20260825"), dict(title="Different episode")):
            self.assertFalse(matching_video(episode, {**candidate, **changed}))

    def test_fallback_does_not_download_audio_from_a_title_match_alone(self):
        listener = platform.MODULE
        source = {"title": "An episode with the same title", "show_title": "An independent show",
                  "id": "original", "url": "https://example.com/original", "audio_url": "https://example.com/original.mp3",
                  "duration_minutes": 45, "pub_date": "20260804", "source": "rss"}
        other = {**source, "id": "other", "show_title": "A different show",
                 "url": "https://example.com/other", "audio_url": "https://example.com/other.mp3"}
        self.assertFalse(same_episode_audio(source, other))
        self.assertTrue(same_episode_audio(source, {**source, "audio_url": other["audio_url"]}))
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            listener, "parse_cli_args", return_value=platform.PlatformParsingTests.cli_args(tmp)
        ), patch.object(listener, "resolve_episode_info", return_value=source.copy()), patch.object(
            listener, "search_episode_info", return_value=other
        ), patch.object(listener, "download_audio", return_value=False) as download, patch.object(
            listener, "transcribe_with_fallback"
        ) as transcribe:
            with self.assertRaisesRegex(ValueError, "身份可验证的同集备用音频"):
                listener.main()
            self.assertEqual(download.call_args.args[0], source["audio_url"])
            self.assertEqual(download.call_count, 1)
            transcribe.assert_not_called()

    def test_source_quality_rejects_bad_audio_alignment_and_repetition(self):
        quality = score_transcript("a complete original transcript for a short sample.", [], 0, "publisher")
        self.assertTrue(quality["accepted"])
        self.assertNotIn("timing", quality["components"])
        repeated = score_transcript("同一句话不停重复" * 120, [], 1, "publisher")
        self.assertIn("repetitive_text", repeated["reasons"])
        wrong = score_transcript("播客语言明显属于中文。 " * 80, [], 1, "publisher", "en")
        self.assertIn("language_mismatch", wrong["reasons"])
        gap = score_transcript(" ".join(f"word{i} contains content" for i in range(200)),
                               [{"start": 0, "end": 3}, {"start": 179, "end": 180}], 3, "publisher")
        self.assertIn("invalid_or_discontinuous_timeline", gap["reasons"])

    def test_show_notes_only_offer_explicit_transcript_links(self):
        info = {"url": "https://example.com/episode", "show_notes": (
            '<a href="full.vtt"><b>Full Transcript</b></a>'
            '<a href="article.txt">Article</a><a href="javascript:void(0)">Transcript</a>'
            '<a rel href="http://[bad">Transcript</a>')}
        self.assertEqual([r["url"] for r in show_notes_tracks(info)], ["https://example.com/full.vtt"])

    def test_language_hint_and_explicit_sensevoice_sentences(self):
        self.assertEqual(language_hint("en-US"), "en")
        self.assertIsNone(language_hint("unknown"))
        self.assertIsNone(language_hint("mixed"))
        expected = {"start": 1.2, "end": 3.4, "text": "Hello world."}
        self.assertEqual(sentence_segments([{"start": 1200, "end": 3400, "text": " Hello world. "}], str.strip), [expected])
        self.assertEqual(sentence_segments([{"text": "Unknown timing."}], str.strip), [])

    def test_single_long_paragraph_splits_without_losing_original_words(self):
        text = " ".join(f"Sentence {index} includes unique evidence." for index in range(300))
        segments = paragraph_segments(text)
        self.assertGreater(len(segments), 5)
        self.assertEqual("".join(text.split()), "".join("".join(segment["text"].split()) for segment in segments))
        self.assertTrue(all(len(segment["text"]) <= 1000 and segment["start"] is None for segment in segments))

    def test_cli_failure_and_doctor_are_json(self):
        with tempfile.TemporaryDirectory() as output:
            for args in (["doctor"], ["verify", "missing", "--output-dir", output, "--json"]):
                result = subprocess.run([sys.executable, "-m", "moc_podcast.cli", *args], cwd=ROOT,
                                        capture_output=True, text=True, check=False)
                manifest = json.loads(result.stdout)
                self.assertEqual(manifest["manifest_version"], 1)
                self.assertEqual(manifest["ok"], args[0] == "doctor")

    def test_standard_ingest_uses_untimed_publisher_text_without_media(self):
        listener = platform.MODULE
        info = {
            "id": "fixture", "title": "Test episode", "show_title": "Publisher", "pub_date": "20260804",
            "url": "https://example.com/episode", "audio_url": "https://example.com/episode.mp3",
            "language": "en", "duration_minutes": 0.5, "cover_url": "https://example.com/cover.png",
            "show_notes": '<a href="episode.txt">Transcript</a><img src="episode.png">',
        }

        def download_transcript(url, path, **kwargs):
            self.assertEqual(url, "https://example.com/episode.txt")
            self.assertIn("deadline", kwargs)
            path.write_text("This first paragraph has enough original text.\nAnd this paragraph has the second quotation.")
            return {"ok": True}

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"PREFER_PUBLISHER_TRANSCRIPT": "1"}), patch.object(
            listener, "parse_cli_args", return_value=platform.PlatformParsingTests.cli_args(tmp, workflow_mode="standard")
        ), patch.object(listener, "resolve_episode_info", side_effect=lambda _: info.copy()), patch.object(
            listener, "download_http_resource", side_effect=download_transcript
        ), patch.object(listener, "download_shownotes_image") as images, patch.object(
            listener, "download_audio"
        ) as audio, patch.object(listener, "transcribe_with_fallback") as asr:
            listener.main()
            path = next((Path(tmp) / ".jobs").glob("*/result.json"))
            result = json.loads(path.read_text())
            self.assertEqual(result["evidence_mode"], "paragraph")
            self.assertEqual(result["transcription_quality"]["score"], 100)
            self.assertTrue(listener.verify_result_artifacts(result)["ok"])
            segments = json.loads(Path(result["segments_path"]).read_text())
            self.assertEqual([seg["paragraph"] for seg in segments], [1, 2])
            self.assertTrue(all(seg["start"] is None for seg in segments))
            images.assert_not_called()
            audio.assert_not_called()
            asr.assert_not_called()

    def test_whisper_passes_language_hint_or_auto_detection(self):
        listener = platform.MODULE
        model = types.SimpleNamespace(transcribe=unittest.mock.Mock(return_value=(
            [types.SimpleNamespace(start=0, end=2, text="Original words.")],
            types.SimpleNamespace(language="en"),
        )))
        engine = types.SimpleNamespace(WhisperModel=lambda *args, **kwargs: model)
        with patch.dict(sys.modules, {"faster_whisper": engine}):
            listener.transcribe_with_whisper(Path("clip.wav"), "base", "", language="en-US")
            self.assertEqual(model.transcribe.call_args.kwargs["language"], "en")
            listener.transcribe_with_whisper(Path("clip.wav"), "base", "")
            self.assertIsNone(model.transcribe.call_args.kwargs["language"])


if __name__ == "__main__":
    unittest.main()
