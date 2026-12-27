import asyncio
import io
import json
import unittest
import wave
import zipfile
from unittest.mock import patch

from tts_core import (
    Boundary, EdgeEngine, Synthesis, SAMPLE_RATE, artifacts, decode_pcm, encode_mp3,
    generate, safe_stem, split_text, split_script, timestamp, wav_bytes, zip_files,
)


def fixture(samples):
    return wav_bytes(bytes(samples * 2))


class FakeEngine:
    name = "fake"
    def __init__(self, items):
        self.items = iter(items)

    async def synthesize(self, text, voice, rate, volume):
        return next(self.items)


def make_result():
    # segment 1: 2.123375 sec; speech stops at 1.2 sec
    # segment 2: 1.001 sec; starts 250 ms after actual segment audio
    engine = FakeEngine([
        Synthesis(fixture(50961), "wav", (Boundary(1_000_000, 11_000_000, "第一句。"),)),
        Synthesis(fixture(24024), "wav", (Boundary(2_000_000, 5_000_000, "第二句。"),)),
    ])
    return asyncio.run(generate("第一句。\n第二句。", "zh-TW-HsiaoChenNeural",
                                gap_ms=250, engine=engine))


class SplitTests(unittest.TestCase):
    def test_long_without_punctuation(self):
        source = "臺" * 2201
        chunks = split_text(source)
        self.assertEqual([len(c) for c in chunks], [1000, 1000, 201])
        self.assertEqual("".join(chunks), source)

    def test_preserve_paragraphs(self):
        chunks = split_script("  甲。\n\n  乙。丙。丁。戊。  ", 4)
        self.assertEqual([(c.paragraph, c.part, c.text) for c in chunks],
                         [(1, 1, "甲。"), (2, 1, "乙。丙。"), (2, 2, "丁。戊。")])

    def test_utf8_escaped_limit(self):
        self.assertEqual("".join(split_text("&" * 1000)), "&" * 1000)
        self.assertTrue(all(len(c) <= 700 for c in split_text("&" * 1000)))

    def test_empty(self):
        with self.assertRaisesRegex(ValueError, "請輸入"):
            asyncio.run(generate(" \n ", "voice"))

    def test_invalid_limit(self):
        with self.assertRaises(ValueError):
            split_script("hello", 0)


class TimelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = make_result()

    def test_cross_segment_offset(self):
        a, b = self.r.segments
        self.assertEqual((a.start_sample, a.end_sample), (0, 50961))
        self.assertEqual(b.start_sample, 56961)
        self.assertEqual((a.end_ms, b.start_ms, b.end_ms), (2123, 2373, 3374))
        self.assertEqual((self.r.cues[0].start_ms, self.r.cues[0].end_ms), (100, 1200))
        self.assertEqual((self.r.cues[1].start_ms, self.r.cues[1].end_ms), (2573, 3073))
        self.assertGreater(b.start_ms, self.r.cues[0].end_ms)

    def test_actual_wav_frames_gap_and_mp3(self):
        with wave.open(io.BytesIO(self.r.wav), "rb") as w:
            self.assertEqual((w.getframerate(), w.getnchannels()), (SAMPLE_RATE, 1))
            self.assertEqual(w.getnframes(), 80985)
        # Real MP3 decode: gapless seekable-file header; piping decoder can include padding.
        decoded = len(decode_pcm(self.r.mp3, "mp3")) // 2
        self.assertLessEqual(abs(decoded - 80985), 1152)

    def test_mp3_input_counts_actual_frames(self):
        mp3 = encode_mp3(bytes(24001 * 2))
        n = len(decode_pcm(mp3, "mp3")) // 2
        engine = FakeEngine([Synthesis(mp3, "mp3"), Synthesis(mp3, "mp3")])
        r = asyncio.run(generate("甲\n乙", "voice", engine=engine))
        self.assertEqual(r.segments[1].start_sample, n)
        self.assertEqual(r.duration_samples, n * 2)

    def test_no_rounded_duration_drift(self):
        # 25 samples = 1.04166 ms; summing rounded segment duration loses time.
        # 30 chunks cause cumulative crossing of the 1 ms threshold.
        engine = FakeEngine([Synthesis(fixture(25), "wav")] * 30)
        r = asyncio.run(generate("\n".join(["字"] * 30), "voice", engine=engine))
        self.assertEqual(r.duration_samples, 750)
        self.assertEqual(r.duration_ms, 31)
        self.assertEqual(r.segments[-1].end_ms, 31)
        self.assertTrue(all(a.end_ms == b.start_ms for a, b in zip(r.segments, r.segments[1:])))

    def test_sentence_clip_and_no_overlap(self):
        engine = FakeEngine([Synthesis(fixture(24000), "wav",
            (Boundary(0, 6_000_000, "甲。"), Boundary(5_000_000, 8_000_000, "乙。")))])
        r = asyncio.run(generate("甲。乙。", "voice", engine=engine))
        self.assertEqual([(c.start_ms, c.end_ms) for c in r.cues], [(0, 600), (600, 1000)])

    def test_fallback_missing_and_partial(self):
        engine = FakeEngine([Synthesis(fixture(24000), "wav"),
                             Synthesis(fixture(24000), "wav", (Boundary(0, 10000, "甲"),))])
        r = asyncio.run(generate("甲\n甲乙", "voice", engine=engine))
        self.assertEqual([c.timing for c in r.cues], ["segment-duration"] * 2)
        self.assertEqual([c.text for c in r.cues], ["甲", "甲乙"])

    def test_failure_not_partial_output(self):
        engine = FakeEngine([Synthesis(fixture(24000), "wav"), Synthesis(b"", "wav")])
        with self.assertRaisesRegex(RuntimeError, "第 2 段"):
            asyncio.run(generate("甲\n乙", "voice", engine=engine))

    def test_export_formats(self):
        files = artifacts(self.r, "教學")
        self.assertEqual(len(files), 6)
        self.assertIn("00:00:02,573 --> 00:00:03,073", files["教學.srt"].decode())
        self.assertIn("WEBVTT\n\n", files["教學.vtt"].decode())
        self.assertIn("00:00:02.573 --> 00:00:03.073", files["教學.vtt"].decode())
        self.assertTrue(files["教學_timeline.csv"].startswith(b"\xef\xbb\xbf"))
        j = json.loads(files["教學_timeline.json"])
        self.assertEqual(j["duration_samples"], 80985)
        with zipfile.ZipFile(io.BytesIO(zip_files(files))) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(set(z.namelist()), set(files))

    def test_time_format_and_sanitization(self):
        self.assertEqual(timestamp(3600123), "01:00:00,123")
        self.assertEqual(timestamp(3600123, True), "01:00:00.123")
        self.assertEqual(safe_stem("../CON.txt"), "tts_CON")
        self.assertNotIn("/", safe_stem("a/b.txt"))


class EdgeAdapterTests(unittest.TestCase):
    def test_stream_adapter(self):
        class MockCommunicate:
            def __init__(self, text, voice, **kwargs):
                assert kwargs["boundary"] == "SentenceBoundary"
            async def stream(self):
                yield {"type": "audio", "data": b"abc"}
                yield {"type": "SentenceBoundary", "offset": 20000, "duration": 30000, "text": "你好"}
                yield {"type": "audio", "data": b"def"}
        with patch("edge_tts.Communicate", MockCommunicate):
            result = asyncio.run(EdgeEngine().synthesize("你好", "voice", "+0%", "+0%"))
        self.assertEqual(result.audio, b"abcdef")
        self.assertEqual(result.boundaries, (Boundary(20000, 30000, "你好"),))


if __name__ == "__main__":
    unittest.main()
