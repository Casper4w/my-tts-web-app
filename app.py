"""TTS Pro V3.1: choose an engine before any synthesis; no automatic switching."""
import asyncio
import shutil

import streamlit as st

from tts_core import (
    VOICES, artifacts, generate, generate_imported, safe_stem, split_script,
    timeline_rows, timestamp, zip_files,
)

BLUE = "藍鵲 V2  ·  BlueMagpie"
EDGE = "Edge TTS  ·  曉臻等 7 種聲音"
BLUE_URL = "https://tts.openformosa.com/?lang=zh"
VERSION = "V3.1"


def read_text(upload):
    raw = upload.getvalue()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp950")


def progress_callback(bar):
    return lambda i, n: bar.progress(i/n, text=f"已完成 {i}/{n} 段")


def display_result(result, stem, key):
    st.subheader(stem)
    st.caption(f"引擎：{result.engine}｜語音：{result.voice}｜語速 {result.rate}｜"
               f"音量 {result.volume}｜音高 {result.pitch}｜段間停頓 {result.gap_ms} ms")
    a, b, c = st.columns(3)
    a.metric("總長", timestamp(result.duration_ms, True))
    b.metric("旁白分段", len(result.segments))
    c.metric("字幕段數", len(result.cues))
    fallback = sum(s.timing == "segment-duration" for s in result.segments)
    if fallback:
        st.warning(f"{fallback} 段以實際整段音訊起訖生成字幕，沒有可靠句內時間碼；"
                   "請人工聽檢，這不代表逐句強制對齊。")
    st.audio(result.wav, format="audio/wav")
    st.dataframe(timeline_rows(result), hide_index=True, width="stretch")
    with st.expander("字幕預覽"):
        st.dataframe([{"開始": timestamp(c.start_ms), "結束": timestamp(c.end_ms),
                       "字幕": c.text, "時間來源": c.timing} for c in result.cues],
                     hide_index=True, width="stretch")
    files = artifacts(result, stem)
    st.download_button("下載完整 ZIP（音訊、字幕、時間軸）", zip_files(files),
                       file_name=f"{safe_stem(stem)}_V3.zip", mime="application/zip",
                       key=key+"_zip", on_click="ignore")
    mime = {"mp3": "audio/mpeg", "wav": "audio/wav", "srt": "application/x-subrip",
            "vtt": "text/vtt", "csv": "text/csv", "json": "application/json"}
    for names in [list(files)[:3], list(files)[3:]]:
        for col, name in zip(st.columns(3), names):
            ext = name.rsplit(".", 1)[-1]
            col.download_button(f"下載 {ext.upper()}", files[name], name,
                                mime=mime[ext], key=f"{key}_{ext}", on_click="ignore")


def preview(text, max_chars):
    chunks = split_script(text, max_chars)
    if chunks:
        with st.expander(f"切分預覽（{len(chunks)} 段）"):
            st.dataframe([{"段次": i, "場景": c.paragraph, "場景內分段": c.part,
                           "文字": c.text} for i, c in enumerate(chunks, 1)],
                         hide_index=True, width="stretch")
    return chunks


def show_blue():
    st.caption("OpenFormosa 官方試用：每段最多 200 字、下載 WAV。"
               "額度與排隊由官方管理；系統不會代替你發送合成，也不會自動切換引擎。")
    with st.expander("長文分段與 WAV 字幕整理", expanded=True):
        st.caption("輸入腳本或上傳 TXT，再選一份原稿。每非空白行代表一場景；"
                   "每次最多 175 字以預留停頓及重音標記空間。")
        draft = st.text_area("原稿", height=120, key="blue_text")
        uploads = st.file_uploader("或選擇多個 TXT", type="txt",
                                   accept_multiple_files=True, key="blue_sources")
        sources = [("原稿", draft)] if draft.strip() else []
        for i, upload in enumerate(uploads, 1):
            try:
                content = read_text(upload)
                if content.strip():
                    sources.append((f"{i:02d}_{safe_stem(upload.name)}", content))
            except UnicodeDecodeError:
                st.error(f"{upload.name} 無法解碼，請另存成 UTF-8 或 Big5。")
        if sources:
            selected = st.selectbox("選擇原稿", range(len(sources)),
                                    format_func=lambda i: sources[i][0], key="blue_script")
            stem, text = sources[selected]
            chunks = split_script(text, 175)
            idx = st.selectbox("選擇段落", range(len(chunks)),
                               format_func=lambda i: f"{i+1:03d} / {len(chunks)}　·　{len(chunks[i].text)} 字",
                               key="blue_segment")
            st.code(chunks[idx].text, language=None, wrap_lines=True)
            st.download_button("下載所有分段 TXT", zip_files({
                f"{i:03d}.txt": chunk.text.encode("utf-8-sig")
                for i, chunk in enumerate(chunks, 1)
            }), file_name=f"{safe_stem(stem)}_分段.zip", mime="application/zip", on_click="ignore")
            st.divider()
            st.markdown("**合成後整理字幕與時間軸（不消耗額外語音額度）**")
            st.caption("將對應段落的官方 WAV 分別命名為 001.wav、002.wav…，"
                       "依段次上傳（不依上傳順序）。每段對應一個字幕，沒有句內時間碼。")
            wavs = st.file_uploader("上傳已合成的 WAV", type="wav", accept_multiple_files=True,
                                    key="blue_audio")
            gap = st.slider("段間停頓 (毫秒)", 0, 3000, 0, step=50, key="blue_gap")
            ffmpeg_ok = bool(shutil.which("ffmpeg"))
            if not ffmpeg_ok:
                st.warning("此環境尚無 FFmpeg；官方合成及分段仍可使用。")
            if st.button("建立字幕及旁白時間軸", type="primary", key="blue_assemble",
                         disabled=not wavs or not ffmpeg_ok):
                st.session_state.pop("blue_result", None)
                bar = st.progress(0)
                try:
                    result = asyncio.run(generate_imported(
                        text, [(w.name, w.getvalue()) for w in wavs], gap,
                        on_progress=progress_callback(bar)))
                    st.session_state.blue_result = (safe_stem(stem), result)
                except Exception as exc:
                    st.error(str(exc))
                finally:
                    bar.empty()
        if "blue_result" in st.session_state:
            stem, result = st.session_state.blue_result
            st.caption("以下為上次成功整理的成果。修改原稿、音檔或停頓後請重新整理。")
            display_result(result, stem, "blue")
    st.caption("請自行貼上分段原稿並按「唸出來」，下載後再上傳到上方。"
               "原稿與實際生成音訊的文字需一致；系統不會分析或驗證音檔說了什麼。")
    st.link_button("另開藍鵲官方頁面", BLUE_URL)
    if hasattr(st, "iframe"):
        st.iframe(BLUE_URL, height=920)
    else:
        import streamlit.components.v1 as components
        components.iframe(BLUE_URL, height=920, scrolling=True)
    st.caption("輸出請標示「AI 合成語音」。複製他人聲音前須取得本人明確授權。")
    st.markdown("[OpenFormosa 使用規範](https://openformosa.com/acceptable-use/)")


def show_edge():
    st.caption("長文與批次合成：文字會交由 Microsoft Edge 語音服務。"
               "使用 WAV 剪輯，SRT／VTT 匯入字幕，CSV 安排分鏡。")
    if not shutil.which("ffmpeg"):
        st.error("語音時間軸需 FFmpeg；若剛部署，請等待系統套件安裝，或檢查 packages.txt。")
        return
    name = st.selectbox("聲音", list(VOICES), key="edge_voice")
    a, b, c = st.columns(3)
    rate = a.slider("語速 (%)", -50, 50, 0, key="edge_rate")
    volume = b.slider("音量 (%)", -50, 50, 0, key="edge_volume")
    pitch = c.slider("音高 (Hz)", -30, 30, 0, key="edge_pitch")
    a, b = st.columns(2)
    max_chars = a.number_input("單段最多字數", 20, 1000, 1000, step=20,
                               help="每非空白行對應一個場景，長行再切分。")
    gap = b.slider("段間停頓 (毫秒)", 0, 3000, 0, step=50, key="edge_gap")
    settings = dict(voice=VOICES[name], rate=f"{rate:+d}%", volume=f"{volume:+d}%",
                    pitch=f"{pitch:+d}Hz", max_chars=int(max_chars), gap_ms=int(gap))
    single, batch = st.tabs(["單一長文本", "批次檔案處理"])

    def synth(text, bar):
        return asyncio.run(generate(text, **settings, on_progress=progress_callback(bar)))

    with single:
        stem = st.text_input("輸出名稱", "教學旁白", key="edge_name")
        draft = st.text_area("旁白文字", height=225, key="edge_draft",
                             placeholder="每行一個場景。\n第二個場景。")
        preview(draft, int(max_chars))
        if st.button("開始轉換", type="primary", key="single", disabled=not draft.strip()):
            st.session_state.pop("edge_single_result", None)
            bar = st.progress(0)
            try:
                result = synth(draft, bar)
                st.session_state.edge_single_result = (safe_stem(stem), result)
            except Exception as exc:
                st.error(f"Edge TTS 轉換失敗，未切換引擎。{exc}")
            finally:
                bar.empty()
        if "edge_single_result" in st.session_state:
            used, result = st.session_state.edge_single_result
            st.caption("以下為上次成功合成；修改文字或設定後請重新轉換。")
            display_result(result, used, "edge_single")
    with batch:
        files = st.file_uploader("上傳一或多個 TXT（UTF-8 或 Big5）", type="txt",
                                 accept_multiple_files=True, key="batch_files")
        if st.button("開始批次處理", type="primary", key="batch", disabled=not files):
            tracks, errors = [], []
            st.session_state.pop("edge_batch_result", None)
            for i, upload in enumerate(files, 1):
                bar = st.progress(0, text=f"{i}/{len(files)} {upload.name}")
                try:
                    text = read_text(upload)
                    result = synth(text, bar)
                    tracks.append((f"{i:03d}_{safe_stem(upload.name)}", result))
                except UnicodeDecodeError:
                    errors.append(f"{upload.name} 無法解碼，請另存為 UTF-8 或 Big5。")
                except Exception as exc:
                    errors.append(f"{upload.name}：{exc}")
                finally:
                    bar.empty()
            st.session_state.edge_batch_result = (tracks, errors)
        if "edge_batch_result" in st.session_state:
            tracks, errors = st.session_state.edge_batch_result
            st.caption(f"上次成功批次 {len(tracks)} 份；各檔時間從零開始。")
            for problem in errors:
                st.warning(problem)
            if tracks:
                all_files = {}
                for title, result in tracks:
                    all_files.update({f"{title}/{n}": b for n,b in artifacts(result,title).items()})
                st.download_button("全部下載 ZIP", zip_files(all_files), "tts_batch_v3.zip",
                                   "application/zip", key="all_zip", on_click="ignore")
                for i, (title, result) in enumerate(tracks):
                    with st.expander(title):
                        display_result(result, title, f"edge_batch_{i}")


def main():
    st.set_page_config(page_title="個人 AI 語音助理 Pro V3.1",
                       page_icon="🎙️", layout="wide")
    st.title(f"AI 文字轉語音 {VERSION}")
    engine = st.selectbox("語音引擎", [BLUE, EDGE], index=None, key="engine",
                          placeholder="請選擇語音引擎")
    if engine is None:
        st.markdown("**藍鵲 V2**　台灣華語、中英混讀、停頓與重音；官方試用 WAV，"
                    "可手動匯入各段、合併並產生字幕。")
        st.markdown("**Edge TTS**　曉臻等 7 種聲音；長文本、批次語音、句級字幕與時間軸。")
        st.info("選擇引擎後再開始；兩種服務都有可能限制用量，系統不會自動切換。")
    elif engine == BLUE:
        show_blue()
    elif engine == EDGE:
        show_edge()
    st.divider()
    st.caption(f"TTS Pro {VERSION} · 請勿輸入未獲授權的公司機密、客戶或個人資料。")


if __name__ == "__main__":
    main()
