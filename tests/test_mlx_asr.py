"""Local MLX Whisper integration without downloading a model."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

from moc_podcast import mlx_asr
import test_platform_parsing as platform


class MLXASRTests(unittest.TestCase):
    def test_plans_twenty_minute_chunks_and_overlap(self):
        windows = list(mlx_asr.audio_windows(2501, 1200, 10))
        self.assertEqual(windows, [
            mlx_asr.AudioWindow(0, 1210, 0, 1200),
            mlx_asr.AudioWindow(1190, 2410, 1200, 2400),
            mlx_asr.AudioWindow(2390, 2501, 2400, 2501),
        ])

    def test_boundary_deduplication_retains_uncovered_speech(self):
        left = mlx_asr.AudioWindow(0, 12, 0, 10)
        right = mlx_asr.AudioWindow(8, 20, 10, 20)
        segments = mlx_asr.merge_windows([
            (left, [{"start": 9, "end": 10.2, "text": "Repeated phrase."}]),
            (right, [
                {"start": 8, "end": 8.9, "text": "Uncovered phrase."},
                {"start": 9.8, "end": 10.9, "text": "Repeated phrase"},
                {"start": 11, "end": 12, "text": "Next phrase."},
            ]),
        ])
        self.assertEqual([row["start"] for row in segments], [8, 9, 11])
        self.assertEqual(len(segments), 3)

    def test_rejects_invented_or_nontimed_segments(self):
        window = mlx_asr.AudioWindow(0, 8, 0, 8)
        with self.assertRaises(mlx_asr.MLXASRError):
            mlx_asr.clip_segments({"segments": [{"start": 8, "end": 9, "text": "Outside window."}]}, window)
        with self.assertRaises(mlx_asr.MLXASRError):
            mlx_asr.clip_segments({"text": "Untimed.", "segments": []}, window)

    def test_hints_select_short_terms_instead_of_notes_body(self):
        hint = mlx_asr.mlx_hints("测试标题", ["嘉宾", "嘉宾"], "阅读《技术测试》。这里不是词表正文。MLX 和 API。")
        self.assertEqual(hint, "测试标题 / 嘉宾 / 技术测试 / MLX / API")
        self.assertLessEqual(len(mlx_asr.mlx_hints("很长的标题" * 100, [], "")), 240)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg utilities required")
    def test_real_ffmpeg_windows_and_mixed_language_backend_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "input.wav"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                            "sine=frequency=350:duration=5", "-ac", "2", str(source)], check=True)
            shapes = []

            def transcribe(path, **kwargs):
                audio_shape = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "a:0",
                                                       "-show_entries", "stream=sample_rate,channels",
                                                       "-of", "csv=p=0", path], text=True).strip()
                shapes.append(audio_shape)
                self.assertEqual(kwargs["path_or_hf_repo"], "local-fixture")
                self.assertFalse(kwargs["condition_on_previous_text"])
                self.assertIsNone(kwargs["language"])
                self.assertIsNone(kwargs["initial_prompt"])
                return {"language": "en" if len(shapes) == 1 else "zh",
                        "segments": [{"start": 0.5, "end": 0.8, "text": f"Spoken {len(shapes)}"}]}

            with patch.object(mlx_asr, "supported_host", return_value=True), patch.dict(
                sys.modules, {"mlx_whisper": types.SimpleNamespace(transcribe=transcribe)}
            ), patch.dict(os.environ, {"MLX_ASR_HINTS": "0", "MLX_WHISPER_MODEL": "local-fixture"}):
                result = mlx_asr.transcribe(source, duration=5, language="zh-en",
                                            prompt="Disabled hint", chunk_seconds=2, overlap_seconds=1)
            self.assertEqual(shapes, ["16000,1"] * 3)
            self.assertEqual(result["language"], "mixed")
            self.assertFalse(result["asr_diagnostics"]["hotwords_used"])
            self.assertEqual(result["asr_provider"], "mlx")
            self.assertEqual([row["start"] for row in result["segments"]], [0.5, 1.5, 3.5])

    def test_legacy_route_falls_back_to_whisper_with_reason(self):
        local = Mock(return_value={"text": "Local transcript.",
                                   "segments": [{"start": 0, "end": 2, "text": "Local transcript."}]})
        with patch.object(mlx_asr, "transcribe", side_effect=mlx_asr.MLXASRError("fixture runtime unavailable")), patch.object(
            platform.MODULE, "transcribe_with_whisper", local
        ):
            result = platform.MODULE.transcribe_with_fallback(
                Path("input.wav"), "base", "", engine="mlx", duration_minutes=1, require_timestamps=True,
            )
        local.assert_called_once()
        self.assertEqual(result["asr_provider"], "local")
        self.assertEqual(result["asr_diagnostics"], {"mlx_fallback": "fixture runtime unavailable"})


if __name__ == "__main__":
    unittest.main()
