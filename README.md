# AI 文字轉語音（TTS）Pro V3.1

原始專案透過 Gemini CLI 開發，保留桌面版與 Streamlit 網頁版。

**線上版**：https://my-tts-web-app-casperl.streamlit.app/

## 網頁功能

- 不預選引擎，不自動切換；選擇後才顯示功能。
- 藍鵲 V2：保留 OpenFormosa 官方試用頁、每段最多 175 字的長文助手、UTF-8/Big5 TXT、分段下載；使用者自行在官方頁合成 WAV（受官方額度限制）。選定原稿後，可將對應 WAV 命名 001.wav、002.wav… 上傳，依實際音訊時長合併並輸出每段字幕；不消耗額外語音額度，不聲稱有句內對齊。
- Edge TTS：保留七款語音、台灣曉臻、語速／音量／音高、單筆長文及批次 TXT（UTF-8、CP950）；新增 SRT、VTT、WAV、MP3、CSV／JSON 逐段時間軸與 ZIP。每個檔案獨立從零開始。
- 每個非空白行為一個場景；長行再切分。可加入段間停頓。
- 每段解碼為 24kHz mono 16-bit PCM，依實際取樣數累加前段時長與靜音。Edge SentenceBoundary 的局部 100ns 時碼轉為取樣後加上段起點，最後才換算毫秒；事件不全時改用整段實際時間。剪輯應用 WAV 避免 MP3 encoder delay/padding 的播放器差異。
- 語音結果存放 session 記憶體（重新整理可能遺失），請即時下載；大量文件建議分批。

## 本機安裝（Windows PowerShell）

安裝 Python 3.12 與 FFmpeg（需要 libmp3lame），已安裝可以跳過：

```powershell
winget install --id Python.Python.3.12 -e
winget install --id Gyan.FFmpeg -e
```

重新開啟 PowerShell，進入本專案根目錄：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
```

本機測試：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tests\live_edge.py
```

Streamlit Community Cloud 透過根目錄 requirements.txt / packages.txt 安裝依賴（含 FFmpeg）。主分支更新將觸發重新部署。

## 實測狀態

- 21/21 離線自動化測試通過（Python 3.12.16，Streamlit 1.69.0，edge-tts 7.4.2，FFmpeg 7.1.6）。
- 使用真實 FFmpeg 編解碼及 Streamlit AppTest，其中 Edge 語音事件與合成模擬；藍鵲 WAV 上傳以測試 PCM 音檔驗證跨段偏移及檔名排序，非官方模型現場語音。
- 測試案例：第一段 50,961 samples、250ms（6,000 samples）停頓、第二段起點 56,961 samples（2.373秒），整體 80,985 samples（3.374秒）。
- 線上 Edge 實際新版本語音、Windows 真機及剪輯軟體同步需現場確認；此前測試環境 TLS 憑證驗證失敗，未關閉 TLS。
- BreezyVoice：預留 TTSEngine 介面，未安裝或串接。可考慮獨立 Python 3.10/容器服務並回傳 WAV 與局部時間碼（缺時間碼則整段字幕）。沒有經過實際語音驗證。

## 桌面版

原 my_tts_app.py 未更動。使用 `python my_tts_app.py` 啟動（桌面依賴請依原環境安裝）。

**隱私**：請勿將未獲授權的企業、客戶或個人資訊送到第三方語音服務；使用聲音複製需先取得本人授權。
