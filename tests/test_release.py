import asyncio
import unittest
from pathlib import Path
from unittest.mock import patch
from streamlit.testing.v1 import AppTest

from tts_core import generate_imported, numbered_wavs
from test_core import fixture, make_result

APP = str(Path(__file__).resolve().parents[1] / "app.py")
BLUE = "藍鵲 V2  ·  BlueMagpie"
EDGE = "Edge TTS  ·  曉臻等 7 種聲音"


class ImportedTests(unittest.TestCase):
    def test_wavs_order_and_clock(self):
        r = asyncio.run(generate_imported("甲。\n乙。", [
            ("002.wav", fixture(24024)),
            ("001.wav", fixture(50961)),
        ], gap_ms=250))
        self.assertEqual(r.duration_samples, 80985)
        self.assertEqual(r.segments[1].start_sample, 56961)
        self.assertEqual([c.timing for c in r.cues], ["segment-duration"] * 2)
        self.assertEqual([c.text for c in r.cues], ["甲。", "乙。"])
        self.assertEqual(r.engine, "bluemagpie-wav-import")

    def test_bad_filenames_and_missing(self):
        with self.assertRaises(ValueError):
            numbered_wavs([("download.wav", b"x")], 1)
        with self.assertRaises(ValueError):
            numbered_wavs([("002.wav", b"x")], 2)
        with self.assertRaises(ValueError):
            numbered_wavs([("001.wav", b"x"), ("01.wav", b"y")], 2)


class ReleaseUI(unittest.TestCase):
    def test_chooser_no_default(self):
        with patch("tts_core.generate") as call:
            at = AppTest.from_file(APP).run()
        self.assertEqual(len(at.exception), 0)
        self.assertIsNone(at.selectbox(key="engine").value)
        call.assert_not_called()
        self.assertEqual(len(at.button), 0)

    def test_edge_pitch_and_single(self):
        at = AppTest.from_file(APP).run()
        at.selectbox(key="engine").set_value(EDGE).run()
        self.assertEqual(len(at.exception), 0)
        self.assertEqual(at.selectbox(key="edge_voice").value, "台灣-曉臻 (女)")
        at.slider(key="edge_pitch").set_value(10)
        at.text_area(key="edge_draft").set_value("第一句。\n第二句。").run()
        received = []
        result = make_result()
        async def fake(text, **kwargs):
            received.append(kwargs)
            return result
        with patch("tts_core.generate", new=fake):
            at.button(key="single").click().run()
        self.assertEqual(len(at.exception), 0)
        self.assertEqual(received[0]["pitch"], "+10Hz")
        self.assertEqual(at.session_state["edge_single_result"][1].duration_samples, 80985)
        at.run()
        self.assertEqual(len(at.exception), 0)

    def test_edge_batch_utf8_big5_independent(self):
        at = AppTest.from_file(APP).run()
        at.selectbox(key="engine").set_value(EDGE).run()
        at.get("file_uploader")[0].set_value([
            ("lesson.txt", "甲".encode(), "text/plain"),
            ("bad.txt", b"\xff", "text/plain"),
            ("lesson.txt", "第二句".encode("cp950"), "text/plain"),
        ]).run()
        received = []
        result = make_result()
        async def fake(text, **kwargs):
            received.append(text)
            return result
        with patch("tts_core.generate", new=fake):
            at.button(key="batch").click().run()
        self.assertEqual(len(at.exception), 0)
        self.assertEqual(received, ["甲", "第二句"])
        tracks, errors = at.session_state["edge_batch_result"]
        self.assertEqual([name for name,_ in tracks], ["001_lesson", "003_lesson"])
        self.assertEqual(len(errors), 1)

    def test_blue_real_wav_upload(self):
        at = AppTest.from_file(APP).run()
        at.selectbox(key="engine").set_value(BLUE).run()
        self.assertEqual(len(at.exception), 0)
        at.text_area(key="blue_text").set_value("甲。\n乙。").run()
        at.get("file_uploader")[1].set_value([
            ("002.wav", fixture(24024), "audio/wav"),
            ("001.wav", fixture(50961), "audio/wav")
        ])
        at.slider(key="blue_gap").set_value(250).run()
        at.button(key="blue_assemble").click().run()
        self.assertEqual(len(at.exception), 0)
        self.assertEqual(at.session_state["blue_result"][1].segments[1].start_sample, 56961)
        self.assertEqual(at.session_state["blue_result"][1].duration_samples, 80985)


if __name__ == "__main__":
    unittest.main()
