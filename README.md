<h1 align="center">
  <img src="docs/assets/icon.svg" alt="" width="56" valign="middle" /> Music Agent
</h1>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-08C?style=flat" alt="授權：MIT" />
  <img src="https://img.shields.io/badge/Python-3.11%20–%203.14-08C?style=flat" alt="Python 3.11 到 3.14" />
  <img src="https://img.shields.io/badge/Windows%20%7C%20macOS-4493F8?style=flat-square" alt="平台：Windows、macOS" />
</p>

<h2 align="center">把一段演奏變成能練的六線譜</h2>

<p align="center">
  丟進影片或錄音，在自己的電腦上抓譜、排指法、修音色。<br />
  看不準的地方，自己改，或交給你選的模型，再接著做。
</p>

<h3 align="center"><a href="#安裝"><ins>安裝</ins></a> &nbsp;·&nbsp; <a href="#第一次使用"><ins>第一次使用 →</ins></a></h3>

<p align="center">
  <img src="docs/assets/hero.png" alt="Music Agent 桌面視窗：左側是專案，中間是波形與六線譜，右側是選取音符的其他按法" width="960" />
</p>

<p align="center"><sub>截圖素材是合成音檔，虛線框是程式標出的待確認音。</sub></p>

## 功能

<table>
<tr>
<td width="42%" valign="middle">

### 本機抓譜

Basic Pitch 在 CPU 上找出音符，再排成按得到的指法。調弦、Capo、把位都能改，改 Capo 只重排指法，不會重新辨識。

</td>
<td width="58%"><img src="docs/assets/practice.png" alt="波形、選段、0.75 倍速與 A/B 循環" width="100%" /></td>
</tr>
<tr>
<td width="42%" valign="middle">

### 外部模型接力

選兩秒，複製 Prompt 和片段，貼到任何工具，再把結果貼回來。每一項都先比對差異，由你勾選才套用。中途關掉程式也沒關係。

</td>
<td width="58%"><img src="docs/assets/handoff.png" alt="貼回 JSON 後逐項比對：新增、修改與格式錯誤" width="100%" /></td>
</tr>
<tr>
<td width="42%" valign="middle">

### 修錄音

高通、EQ、壓縮、限幅。原音和處理版對齊到相同響度，播放中隨時切換，也能盲聽。輸出和原檔等長，可以直接拖回 Ableton。

</td>
<td width="58%"><img src="docs/assets/mix.png" alt="等響度比較與效果參數" width="100%" /></td>
</tr>
</table>

**還有這些：**

- **鎖定**：鎖住單音或整段，重跑、改 Capo、外部結果都不會動到它。
- **復原與另存版本**：每一步編輯都能復原，重開程式後也可以。
- **影格對照**：素材是影片時，點音符就顯示起音前後的畫面，可調整影音偏移。
- **離線六線譜**：匯出 ZIP，解壓縮後用瀏覽器打開就能看譜、播放、放慢。
- **MIDI 與專案 JSON**：MIDI 帶走音高和時間，JSON 可以完整重開。
- **不連外**：沒有帳號、沒有 API 金鑰，程式執行時不送出任何外部請求。

---

## 安裝

需要 [Python](https://www.python.org/downloads/) 3.11 到 3.14。FFmpeg 會隨套件安裝，不必另外處理。

**Windows**

1. 安裝 Python 時勾選「Add python.exe to PATH」。
2. 下載這個專案，對 `start.bat` 點兩下。

**macOS**

對 `start.command` 點兩下，或在終端機執行 `./start.command`。

第一次會在專案資料夾建立 `.venv` 並下載約 130 MB 的套件，完成後佔用約 350 MB。之後可以離線使用。

```bash
start.bat --browser           # 用瀏覽器開啟，不開桌面視窗
start.bat --with-transcribe   # 補裝或重裝本機轉譜
start.bat --port 9000         # 換連接埠
```

Windows 桌面視窗使用系統內建的 WebView2。電腦沒有這個元件時，會自動改用 Edge、Chrome 或預設瀏覽器。

## 第一次使用

**抓一段譜**

1. 按「抓六線譜」，選 WAV、MP3 或 MP4。預設處理前 30 秒，可以在波形上拖曳換段落。
2. 到右側「設定」確認調弦和 Capo。這兩項一開始是假設值，不對的話弦格會全部偏掉。
3. 按「套用並繼續」取得初稿。虛線框是待確認，紅框是衝突。
4. 點音符改按法，拖曳改時間，在弦上點兩下新增。
5. 看不清楚的地方，把選段縮到那兩秒，到「外部接力」建立一份，貼回結果後勾選套用。
6. 按「匯出」。

**修一段錄音**

1. 從 Ableton 匯出單一 WAV，按「修錄音」匯入。吉他和人聲請分開處理。
2. 選一個預設當起點，按播放，邊聽邊切換原音和處理版。
3. 匯出後把 WAV 拖回原本的起點。

| 按鍵 | 動作 |
|---|---|
| 空白鍵 | 播放、暫停 |
| `A`、`B` | 設定循環起點、終點 |
| `←`、`→` | 上一個、下一個音 |
| `L`、`Delete` | 鎖定、刪除選取的音 |
| `Ctrl`+`Z` | 復原 |

---

## 已知限制

- **不宣稱準確率。** 真實錄音只試過一段 32 秒的吉他指彈，而且沒有人工標註可以比對。
- 延音有時仍會被當成新的音。明顯的重複會自動併回前一個音，其餘需要手動刪除，或把起音門檻調高。
- Capo 不會自動判斷，匯入後請先填，弦格才會正確。
- **Windows 尚未實機測試。** 相依套件都有 Windows 版本，但完整流程目前只在 macOS 跑過。
- 只支援單把吉他。不分離樂團、不自動判斷特殊調弦，也不追蹤手指。
- 推弦、泛音和悶音不檢查音高，一律標成待核對。
- 沒填 BPM 時依實際時間排版，不推測小節。
- API 直連、降噪、Reverb 和音準修正都還沒做。
- 匯出的 WAV 不保留原檔的 BWF 時間戳等附加資訊，請對齊原本的起點。

## 開發

```bash
.venv/Scripts/python -m pip install -r requirements-dev.txt   # macOS 為 .venv/bin/python
.venv/Scripts/python -m pytest
```

| 位置 | 內容 |
|---|---|
| `music_agent/models.py` | 資料契約。介面控制項、Prompt schema 和驗證都由此產生 |
| `music_agent/workflow.py` | 步驟、編輯、快取。所有修改都經過這裡 |
| `music_agent/external.py` | 外部接力的 Prompt、驗證與差異比對 |
| `music_agent/transcribe.py`、`fretting.py`、`dsp.py` | 轉譜、指法、音訊處理 |
| `music_agent/server.py`、`static/` | 本機介面。沒有前端建置步驟 |

專案資料存在 `workspace/`，可用環境變數 `MUSIC_AGENT_HOME` 改位置。直接從桌面視窗選檔時只引用原檔，不會複製。目前進度見 [PROGRESS.md](PROGRESS.md)，完整規格見 [Music_Agent_Spec.md](Music_Agent_Spec.md)。

## 授權

[MIT](LICENSE)。音符解碼移植自 Spotify [Basic Pitch](https://github.com/spotify/basic-pitch)（Apache-2.0），模型權重由該套件提供。介面架構與 README 編排參考 [Orca](https://github.com/stablyai/orca)。
