"""TTS Pro Web. Rendering the chooser never starts a synthesis job."""
import asyncio
import io
import re
import zipfile

import edge_tts
import streamlit as st

BLUE = "藍鵲 V2  ·  BlueMagpie"
EDGE = "Edge TTS  ·  曉臻等 7 種聲音"
BLUE_URL = "https://tts.openformosa.com/?lang=zh"

VOICES = {
    "台灣-曉臻 (女)": "zh-TW-HsiaoChenNeural",
    "台灣-雲哲 (男)": "zh-TW-YunJheNeural",
    "中國-曉曉 (女)": "zh-CN-XiaoxiaoNeural",
    "中國-雲希 (男)": "zh-CN-YunxiNeural",
    "香港-曉佳 (女)": "zh-HK-HiuGaaiNeural",
    "美國-Jenny (女)": "en-US-JennyNeural",
    "美國-Guy (男)": "en-US-GuyNeural"
}


def split_text(text, max_chars=1000):
    """Split on phrasing where possible, without losing long unpunctuated text."""
    if max_chars < 1:
        raise ValueError("每段至少需要一個字")
    out = []
    text = text.strip()
    start = 0
    while start < len(text):
        stop = min(start + max_chars, len(text))
        if stop < len(text):
            sample = text[start:stop]
            for marks in ("。！？；!?\n", "，、,；; \t", "."):
                end = max(sample.rfind(m) for m in marks) + 1
                if end >= max_chars // 3 and end > 0:
                    stop = start + end
                    break
        block = text[start:stop]
        if block.strip():
            out.append(block)
        start = stop
    return out


def read_text(upload):
    raw = upload.getvalue()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp950")


def safe_stem(filename):
    stem = re.split(r"[/\\]", filename)[-1]
    stem = re.sub(r'[<>:"|?*\x00-\x1f]', "_", re.sub(r"(?i)\.txt$", "", stem))
    return stem.strip(" .")[:100] or "旁白"


def as_zip(tracks):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for i, (name, blob) in enumerate(tracks, 1):
            archive.writestr(f"{i:02d}_{name}", blob)
    return buf.getvalue()


async def generate_combined_audio(text, voice, rate, volume, pitch):
    audio = io.BytesIO()
    for part in split_text(text):
        start = audio.tell()
        tts = edge_tts.Communicate(
            part, voice, rate=f"{rate:+d}%", volume=f"{volume:+d}%", pitch=f"{pitch:+d}Hz"
        )
        async for message in tts.stream():
            if message["type"] == "audio":
                audio.write(message["data"])
        if audio.tell() == start:
            raise ValueError("沒有收到完整的音訊")
    if not audio.tell():
        raise ValueError("沒有旁白文字")
    return audio.getvalue()


def show_blue():
    st.caption("在下方的 OpenFormosa 官方試用區直接合成。每段最多 200 字，輸出 WAV，額度與排隊狀況由官方管理。")
    with st.expander("長文分段小幫手　·　貼上文字或上傳 TXT"):
        st.caption("先把一般純文字分段，再用每段右上角的複製按鈕，貼到下方「要唸的文字」。"
                   "分段不會送出合成。需要停頓或重音時，請在分段後加上標記。")
        draft = st.text_area("原稿", height=120, key="blue_text")
        uploads = st.file_uploader("或選擇多個文字檔", type="txt",
                                   accept_multiple_files=True, key="blue_sources")
        sources = [("原稿", draft)] if draft.strip() else []
        for upload in uploads:
            try:
                sources.append((safe_stem(upload.name), read_text(upload)))
            except UnicodeDecodeError:
                st.error(f"{upload.name} 無法解碼，請另存成 UTF-8 或 Big5。")
        parts = []
        for name, text in sources:
            for chunk in split_text(text, 175):
                parts.append((name, chunk.strip()))
        if parts:
            i = st.selectbox("選擇段落", range(len(parts)),
                             format_func=lambda j: f"{j+1} / {len(parts)}　{parts[j][0]}　·　{len(parts[j][1])} 字")
            st.code(parts[i][1], language=None, wrap_lines=True)
            st.download_button("下載所有分段 TXT", as_zip([
                (name+".txt", text.encode("utf-8-sig")) for name, text in parts
            ]), file_name="旁白分段.zip", mime="application/zip", on_click="ignore")
    st.caption("請將範例換成自己的文字，再按「唸出來」。用完額度可自行切換引擎，切換前請先下載音檔。")
    st.link_button("另開藍鵲官方頁面", BLUE_URL, help="若瀏覽器限制內嵌播放、下載或驗證，可在新分頁使用。")
    if hasattr(st, "iframe"):
        st.iframe(BLUE_URL, height=920)
    else:
        import streamlit.components.v1 as components
        components.iframe(BLUE_URL, height=920, scrolling=True)
    st.caption("輸出請標示「AI 合成語音」。複製他人的聲音前須取得本人明確授權。")
    st.markdown("[OpenFormosa 使用規範](https://openformosa.com/acceptable-use/)")


def show_edge():
    st.caption("適合長文與多份檔案。按下轉換後，文字會交由 Microsoft Edge 語音服務合成 MP3。")
    name = st.selectbox("聲音", list(VOICES), key="edge_voice")
    a, b, c = st.columns(3)
    rate = a.slider("語速 (%)", -50, 50, 0, key="edge_rate")
    volume = b.slider("音量 (%)", -50, 50, 0, key="edge_volume")
    pitch = c.slider("音高 (Hz)", -30, 30, 0, key="edge_pitch")
    settings = (VOICES[name], rate, volume, pitch)
    label = f"{name}　·　語速 {rate:+d}%　·　音量 {volume:+d}%　·　音高 {pitch:+d} Hz"
    single, batch = st.tabs(["單一長文本", "批次檔案處理"])
    with single:
        draft = st.text_area("旁白文字", height=225, key="edge_draft",
                             placeholder="貼上文字，長文會依標點自動分段。")
        if st.button("開始轉換", type="primary", key="single", disabled=not draft.strip()):
            st.session_state.pop("single_result", None)
            try:
                with st.spinner("正在合成 MP3…"):
                    blob = asyncio.run(generate_combined_audio(draft, *settings))
                    st.session_state.single_result = (label, blob)
            except Exception:
                st.error("Edge TTS 未能完成轉換。請檢查網路或稍後再試，未切換引擎。")
        if "single_result" in st.session_state:
            used, data = st.session_state.single_result
            st.caption("上次合成　" + used)
            st.audio(data, format="audio/mpeg")
            st.download_button("下載 MP3", data, "tts_output.mp3", "audio/mpeg", on_click="ignore")
    with batch:
        files = st.file_uploader("上傳一或多個 TXT 檔案", type="txt",
                                 accept_multiple_files=True, key="batch_files")
        if st.button("開始批次處理", type="primary", key="batch", disabled=not files):
            tracks, errors = [], []
            st.session_state.pop("batch_result", None)
            for i, upload in enumerate(files, 1):
                try:
                    text = read_text(upload)
                    if not text.strip():
                        errors.append(f"第 {i} 份檔案沒有文字。")
                        continue
                    with st.spinner(f"合成第 {i} 份，共 {len(files)} 份…"):
                        data = asyncio.run(generate_combined_audio(text, *settings))
                        tracks.append((safe_stem(upload.name)+".mp3", data))
                except UnicodeDecodeError:
                    errors.append(f"第 {i} 份無法解碼，請另存成 UTF-8 或 Big5。")
                except Exception:
                    errors.append(f"第 {i} 份合成失敗，請單獨重試。")
            st.session_state.batch_result = (label, tracks, errors)
        if "batch_result" in st.session_state:
            used, tracks, errors = st.session_state.batch_result
            st.caption(f"上次批次完成 {len(tracks)} 份　·　{used}")
            for problem in errors:
                st.warning(problem)
            if len(tracks) > 1:
                st.download_button("全部下載 ZIP", as_zip(tracks), "tts_batch.zip",
                                   "application/zip", key="all_mp3", on_click="ignore")
            for i, (title, blob) in enumerate(tracks):
                st.download_button(f"下載 {title}", blob, title, "audio/mpeg",
                                   key=f"mp3_{i}", on_click="ignore")


def main():
    st.set_page_config(page_title="個人 AI 語音助理 Pro", page_icon="🎙️", layout="centered")
    st.title("AI 文字轉語音")
    engine = st.selectbox("語音引擎", [BLUE, EDGE], index=None, key="engine",
                          placeholder="請選擇語音引擎")
    if engine is None:
        st.markdown("**藍鵲 V2**　台灣華語、中英混讀、停頓與重音。單段最多 200 字，可下載 WAV。")
        st.markdown("**Edge TTS**　曉臻等 7 種聲音，可調語速、音量及音高。支援長文和批次 MP3。")
        st.info("選擇引擎後再開始。兩種服務都有可能限制用量，系統不會自動切換。")
    elif engine == BLUE:
        show_blue()
    elif engine == EDGE:
        show_edge()
    st.divider()
    st.caption("TTS Pro Web　·　請勿輸入未獲授權的公司機密、客戶資料或個人資料。")


if __name__ == "__main__":
    main()
