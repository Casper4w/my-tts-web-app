"""Optional online smoke test: run manually, not part of offline unittest suite."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tts_core import generate, artifacts, zip_files


async def main():
    text = "歡迎來到今天的教學。\n接下來，我們開始示範。"
    result = await asyncio.wait_for(generate(text, "zh-TW-HsiaoChenNeural", gap_ms=250), timeout=30)
    assert len(result.segments) == 2
    a, b = result.segments
    assert b.start_sample == a.end_sample + 6000
    assert all(c.end_ms > c.start_ms for c in result.cues)
    assert all(c.end_ms <= result.duration_ms for c in result.cues)
    assert all(a.end_ms <= b.start_ms for a, b in zip(result.cues, result.cues[1:]))
    print("LIVE EDGE SYNTHESIS OK:", result.duration_ms, "ms,",
          len(result.cues), "cues", [s.timing for s in result.segments])
    if any(s.timing != "edge-sentence" for s in result.segments):
        print("WARNING: Sentence metadata was incomplete; inspect actual audio.")
    path = Path("live_edge_result.zip")
    path.write_bytes(zip_files(artifacts(result, "live_edge")))
    print("Saved", path)


if __name__ == "__main__":
    asyncio.run(main())
