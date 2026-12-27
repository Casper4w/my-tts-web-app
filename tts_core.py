"""Audio-clock based TTS assembly. No Streamlit dependency."""
from __future__ import annotations

import asyncio
import csv
import html
import io
import json
import re
import shutil
import subprocess
import wave
import zipfile
from dataclasses import dataclass, asdict
from typing import Protocol, Callable

SAMPLE_RATE = 24_000
SAMPLE_WIDTH = 2
VOICES = {
    "台灣-曉臻 (女)": "zh-TW-HsiaoChenNeural",
    "台灣-雲哲 (男)": "zh-TW-YunJheNeural",
    "中國-曉曉 (女)": "zh-CN-XiaoxiaoNeural",
    "中國-雲希 (男)": "zh-CN-YunxiNeural",
    "香港-曉佳 (女)": "zh-HK-HiuGaaiNeural",
    "美國-Jenny (女)": "en-US-JennyNeural",
    "美國-Guy (男)": "en-US-GuyNeural",
}


@dataclass(frozen=True)
class ScriptChunk:
    paragraph: int
    part: int
    text: str


@dataclass(frozen=True)
class Boundary:
    """Locally relative Edge-style timestamps in 100 ns ticks."""
    offset: int
    duration: int
    text: str


@dataclass(frozen=True)
class Synthesis:
    audio: bytes
    format: str  # "mp3" or "wav"
    boundaries: tuple[Boundary, ...] = ()


class TTSEngine(Protocol):
    """Future adapters return encoded audio + optional local sentence boundaries."""
    name: str
    async def synthesize(self, text: str, voice: str, rate: str, volume: str) -> Synthesis: ...


class EdgeEngine:
    name = "edge-tts"

    def __init__(self, pitch: str = "+0Hz"):
        self.pitch = pitch

    async def synthesize(self, text: str, voice: str, rate: str, volume: str) -> Synthesis:
        import edge_tts
        audio = bytearray()
        boundaries = []
        # A NEW Communicate instance for each external split. Stream offsets are
        # relative to this whole call, including any internal Edge splits.
        stream = edge_tts.Communicate(text, voice, rate=rate, volume=volume,
                                      pitch=self.pitch, boundary="SentenceBoundary")
        async for event in stream.stream():
            if event["type"] == "audio":
                audio.extend(event["data"])
            elif event["type"] == "SentenceBoundary":
                boundaries.append(Boundary(int(event["offset"]), int(event["duration"]),
                                           str(event["text"])))
        if not audio:
            raise RuntimeError("Edge TTS 未回傳音訊。")
        return Synthesis(bytes(audio), "mp3", tuple(boundaries))


def split_script(text: str, max_chars: int = 1000) -> list[ScriptChunk]:
    """One nonblank line = logical scene. Prefer punctuation; hard-limit long sentences."""
    if not 1 <= max_chars <= 1000:
        raise ValueError("切分上限必須介於 1 到 1000 字。")
    result = []
    # Keep scene numbers by nonempty line. Preserve all non-whitespace content.
    for paragraph, line in enumerate((line.strip() for line in text.splitlines()
                                     if line.strip()), 1):
        rest = line
        part = 0
        while rest:
            # Bound both chars and escaped UTF-8 bytes to reduce Edge internal splits.
            limit = min(max_chars, len(rest))
            while len(html.escape(rest[:limit], quote=False).encode("utf-8")) > 3500:
                limit -= 1
            if limit < len(rest):
                prefix = rest[:limit]
                # Avoid breaking a decimal (3.14) as a sentence.
                breaks = list(re.finditer(r"[。！？；!?;]+|(?<!\d)\.|\.(?!\d)", prefix))
                # Prefer a sentence break, then whitespace, then hard split.
                # Do not select very early break if it makes tiny chunks.
                candidates = [m.end() for m in breaks if m.end() >= limit // 2]
                if not candidates:
                    candidates = [m.end() for m in re.finditer(r"\s+", prefix)
                                  if m.end() >= limit // 2]
                if candidates:
                    limit = candidates[-1]
            chunk, rest = rest[:limit].strip(), rest[limit:].lstrip()
            if chunk:
                part += 1
                result.append(ScriptChunk(paragraph, part, chunk))
    return result


def split_text(text: str, max_chars: int = 1000) -> list[str]:
    """V2-compatible public helper."""
    return [c.text for c in split_script(text, max_chars)]


def ffmpeg_run(args: list[str], data: bytes) -> bytes:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("找不到 FFmpeg。請安裝並重新開啟 PowerShell。")
    proc = subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-nostdin", *args],
                          input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          check=False, timeout=180)
    if proc.returncode != 0:
        raise RuntimeError("FFmpeg 轉換失敗：" + proc.stderr.decode("utf-8", "replace")[:800])
    return proc.stdout


def decode_pcm(audio: bytes, fmt: str) -> bytes:
    if fmt not in {"mp3", "wav"} or not audio:
        raise ValueError("音訊為空或格式不支援。")
    pcm = ffmpeg_run(["-f", fmt, "-i", "pipe:0", "-ac", "1", "-ar", str(SAMPLE_RATE),
                     "-f", "s16le", "pipe:1"], audio)
    if not pcm or len(pcm) % SAMPLE_WIDTH:
        raise RuntimeError("解碼後音訊為空或取樣資料不完整。")
    return pcm


def wav_bytes(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(SAMPLE_WIDTH)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)
    return buf.getvalue()


def encode_mp3(pcm: bytes) -> bytes:
    # Seekable in-memory piping does not produce a Xing/LAME gapless header.
    # Use a private temporary output file so encoder delay/padding can be recorded.
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory(prefix="ttspro-v3-") as tmp:
        path = Path(tmp) / "audio.mp3"
        ffmpeg_run(["-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", "1",
                    "-i", "pipe:0", "-c:a", "libmp3lame", "-b:a", "96k",
                    "-write_xing", "1", str(path)], pcm)
        return path.read_bytes()


def samples_to_ms(samples: int) -> int:
    return samples * 1000 // SAMPLE_RATE


def ticks_to_samples(ticks: int) -> int:
    return ticks * SAMPLE_RATE // 10_000_000


def timestamp(ms: int, vtt: bool = False) -> str:
    if ms < 0:
        raise ValueError("Negative timestamp")
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{'.' if vtt else ','}{milli:03d}"


@dataclass(frozen=True)
class Cue:
    segment: int
    start_ms: int
    end_ms: int
    text: str
    timing: str


@dataclass(frozen=True)
class Segment:
    segment: int
    paragraph: int
    part: int
    start_sample: int
    end_sample: int
    start_ms: int
    end_ms: int
    duration_ms: int
    gap_after_ms: int
    timing: str
    text: str


def _lexical(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def local_cues(chunk: ScriptChunk, boundaries: tuple[Boundary, ...], n_samples: int,
               base: int, segment: int) -> tuple[list[Cue], str]:
    """No estimated speech subdivisions. Fallback is explicitly segment-duration only."""
    start_ms = samples_to_ms(base)
    end_ms = samples_to_ms(base + n_samples)
    if end_ms <= start_ms:
        raise RuntimeError("音訊不足 1 毫秒，無法輸出有效字幕。")
    fallback = ([Cue(segment, start_ms, end_ms, chunk.text, "segment-duration")],
                "segment-duration")
    if not boundaries:
        return fallback
    # Guard against missing/mismatched sentence events. A fallback retains all script text.
    if _lexical("".join(b.text for b in boundaries)) != _lexical(chunk.text):
        return fallback
    cues = []
    previous = start_ms
    for b in sorted(boundaries, key=lambda item: item.offset):
        if b.offset < 0 or b.duration <= 0 or not b.text.strip():
            return fallback
        # Edge emits 100 ns ticks, not milliseconds. Clip tiny overflows to
        # actual decoded media, never extend a cue into the next segment.
        a = min(n_samples, ticks_to_samples(b.offset))
        z = min(n_samples, ticks_to_samples(b.offset + b.duration))
        a_ms = max(previous, samples_to_ms(base + a))
        z_ms = samples_to_ms(base + z)
        if a_ms >= z_ms:
            return fallback
        cues.append(Cue(segment, a_ms, z_ms, b.text.strip(), "edge-sentence"))
        previous = z_ms
    return cues, "edge-sentence"


@dataclass
class Result:
    wav: bytes
    mp3: bytes
    segments: list[Segment]
    cues: list[Cue]
    duration_samples: int
    engine: str
    voice: str
    rate: str
    volume: str
    max_chars: int
    gap_ms: int
    pitch: str = "+0Hz"

    @property
    def duration_ms(self) -> int:
        return samples_to_ms(self.duration_samples)


async def generate(text: str, voice: str, rate: str = "+0%", volume: str = "+0%",
                   max_chars: int = 1000, gap_ms: int = 0, engine: TTSEngine | None = None,
                   on_progress: Callable[[int, int], None] | None = None,
                   pitch: str = "+0Hz") -> Result:
    if not 0 <= gap_ms <= 3000:
        raise ValueError("段間停頓必須為 0–3000 ms。")
    chunks = split_script(text, max_chars)
    if not chunks:
        raise ValueError("請輸入有內容的文字。")
    engine = engine or EdgeEngine(pitch)
    pcm = bytearray()
    segments, cues = [], []
    gap_samples = gap_ms * SAMPLE_RATE // 1000
    for i, chunk in enumerate(chunks, 1):
        # Offset = actual sample count of EVERY preceding decoded chunk + inserted silence.
        # Never use prior last subtitle end, text length, or rounded per-chunk durations.
        base = len(pcm) // SAMPLE_WIDTH
        try:
            synthesis = await engine.synthesize(chunk.text, voice, rate, volume)
            raw = decode_pcm(synthesis.audio, synthesis.format)
            n_samples = len(raw) // SAMPLE_WIDTH
            new_cues, timing = local_cues(chunk, synthesis.boundaries, n_samples, base, i)
        except Exception as exc:
            raise RuntimeError(f"第 {i} 段（場景 {chunk.paragraph}）轉換失敗：{exc}") from exc
        start, end = samples_to_ms(base), samples_to_ms(base + n_samples)
        following_gap = gap_ms if i < len(chunks) else 0
        segments.append(Segment(i, chunk.paragraph, chunk.part, base, base + n_samples,
                                start, end, end - start, following_gap, timing, chunk.text))
        cues.extend(new_cues)
        pcm.extend(raw)
        if following_gap:
            pcm.extend(bytes(gap_samples * SAMPLE_WIDTH))
        if on_progress:
            on_progress(i, len(chunks))
    data = bytes(pcm)
    return Result(wav_bytes(data), encode_mp3(data), segments, cues,
                  len(data) // SAMPLE_WIDTH, engine.name, voice, rate, volume, max_chars, gap_ms, pitch)


def subtitle_text(text: str, vtt: bool = False) -> str:
    # Keep single nonempty payload line; do not allow raw markup/cue arrows.
    text = " ".join(text.split())
    if vtt:
        return html.escape(text, quote=False)
    return text.replace("<", "＜").replace(">", "＞")


def srt_text(cues: list[Cue]) -> str:
    return "".join(f"{i}\n{timestamp(c.start_ms)} --> {timestamp(c.end_ms)}\n"
                   f"{subtitle_text(c.text)}\n\n" for i, c in enumerate(cues, 1))


def vtt_text(cues: list[Cue]) -> str:
    return "WEBVTT\n\n" + "".join(f"{timestamp(c.start_ms, True)} --> "
                                   f"{timestamp(c.end_ms, True)}\n{subtitle_text(c.text, True)}\n\n"
                                   for c in cues)


def timeline_rows(result: Result) -> list[dict]:
    return [{
        "段次": s.segment, "場景": s.paragraph, "場景內分段": s.part,
        "開始": timestamp(s.start_ms), "結束": timestamp(s.end_ms),
        "開始(ms)": s.start_ms, "結束(ms)": s.end_ms, "長度(ms)": s.duration_ms,
        "段後停頓(ms)": s.gap_after_ms, "開始取樣": s.start_sample,
        "結束取樣(不含)": s.end_sample,
        "字幕時間來源": s.timing, "旁白": s.text,
    } for s in result.segments]


def timeline_csv(result: Result) -> bytes:
    rows = timeline_rows(result)
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(rows[0]))
    writer.writeheader()
    for row in rows:
        # Excel formula injection guard; JSON preserves the original string exactly.
        for key, value in row.items():
            if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                row[key] = "'" + value
        writer.writerow(row)
    return buf.getvalue().encode("utf-8-sig")


def timeline_json(result: Result) -> bytes:
    return json.dumps({
        "schema_version": 1, "clock": "pcm_s16le", "sample_rate": SAMPLE_RATE,
        "duration_samples": result.duration_samples, "duration_ms": result.duration_ms,
        "engine": result.engine, "voice": result.voice, "rate": result.rate,
        "volume": result.volume, "pitch": result.pitch, "max_chars": result.max_chars, "gap_ms": result.gap_ms,
        "segments": [asdict(s) for s in result.segments],
        "cues": [asdict(c) for c in result.cues],
    }, ensure_ascii=False, indent=2).encode("utf-8")


def safe_stem(filename: str) -> str:
    name = re.split(r"[/\\]", filename)[-1]
    name = re.sub(r"(?i)\.txt$", "", name)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:100].strip(" .")
    if not name or re.match(r"(?i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", name):
        name = "tts_" + name
    return name


def artifacts(result: Result, stem: str) -> dict[str, bytes]:
    stem = safe_stem(stem)
    return {f"{stem}.mp3": result.mp3, f"{stem}.wav": result.wav,
            f"{stem}.srt": srt_text(result.cues).encode("utf-8"),
            f"{stem}.vtt": vtt_text(result.cues).encode("utf-8"),
            f"{stem}_timeline.csv": timeline_csv(result),
            f"{stem}_timeline.json": timeline_json(result)}


def zip_files(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, blob in files.items():
            z.writestr(name, blob)
    return buf.getvalue()


class ImportedWavEngine:
    """Manually obtained WAVs; does not call or consume a TTS service."""
    name = "bluemagpie-wav-import"

    def __init__(self, wavs: list[bytes]):
        self.wavs = iter(wavs)

    async def synthesize(self, text: str, voice: str, rate: str, volume: str) -> Synthesis:
        return Synthesis(next(self.wavs), "wav")


def numbered_wavs(items: list[tuple[str, bytes]], expected: int) -> list[bytes]:
    """Explicit numbering avoids ambiguous upload order or silent mismatches."""
    ordered = {}
    for name, data in items:
        match = re.fullmatch(r"(\d+)\.wav", name, re.IGNORECASE)
        if not match:
            raise ValueError(f"{name}：請以 001.wav、002.wav 等段次命名。")
        index = int(match.group(1))
        if index in ordered:
            raise ValueError(f"第 {index} 段有重複檔名。")
        ordered[index] = data
    if set(ordered) != set(range(1, expected + 1)):
        missing = sorted(set(range(1, expected + 1)) - set(ordered))
        extra = sorted(set(ordered) - set(range(1, expected + 1)))
        raise ValueError(f"WAV 段次不符。缺少：{missing or '無'}；多出：{extra or '無'}。")
    return [ordered[i] for i in range(1, expected + 1)]


async def generate_imported(text: str, items: list[tuple[str, bytes]], gap_ms: int = 0,
                            on_progress=None) -> Result:
    chunks = split_script(text, 175)
    if not chunks:
        raise ValueError("請先輸入旁白原稿。")
    wavs = numbered_wavs(items, len(chunks))
    return await generate(text, "藍鵲 V2（手動匯入）", rate="N/A", volume="N/A",
                          max_chars=175, gap_ms=gap_ms, engine=ImportedWavEngine(wavs),
                          on_progress=on_progress, pitch="N/A")
