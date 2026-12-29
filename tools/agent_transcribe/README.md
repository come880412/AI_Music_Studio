# Codex agent 的採譜程式

2026-12-29 讓 Codex agent（`gpt-6.3-astra`，effort high）自行採譜 10 秒吉他時，它自己寫的分析程式。這裡收錄同一段真實吉他兩次執行的分析程式。

| 位置 | 內容 |
|---|---|
| `evidence.py` | 整合後的通用工具。只量測，不下結論；不用採譜模型，不連網 |
| `originals/` | agent 寫的分析程式，內容未修改，檔名為執行順序。只供查閱，已略去查看檔案和一次性查詢的指令 |

`originals/` 不能直接拿去跑別的素材：時間點、頻率清單、裁切座標都寫死在那 10 秒片段上。

工具只保留 agent 實際用到的功能；它沒用到的（完整 JSON、相似撥弦比對、獨立的驗證指令）已移除。

## 使用

在專案根目錄執行，Python 用 `.venv/bin/python`（Windows 為 `.venv\Scripts\python`）。

```bash
# 一次產生全部證據：evidence.md 和手部截圖
python tools/agent_transcribe/evidence.py pack clip.mp4 -o out --capo 2 --left 747,370,160,180

# 針對疑點追查
python tools/agent_transcribe/evidence.py peaks clip.mp4 500 989
python tools/agent_transcribe/evidence.py track clip.mp4 1580 2220 --freqs 185,220,329,370

# 由精簡草稿產生 result.json：自動補上收音時間與量測依據
python tools/agent_transcribe/evidence.py check clip.mp4 draft.txt --capo 2 -o result.json
```

草稿每行是「起音毫秒 弦.格 弦.格」，例如 `500 3.0 1.2`。沒把握的音加 `?`，`#` 開頭的行是疑慮說明。

`--left`、`--right` 是手部裁切範圍（X,Y,寬,高，單位為像素），每支影片都要自己指定。

## 功能與來源

| 功能 | 來源 |
|---|---|
| 頻譜峰值 `peaks` | `guitar_1/06_base`、`guitar_2/05_spec` |
| 撥弦時間 `onsets` | `guitar_1/10_flux`、`guitar_2/07_attack` |
| 起音前後的泛音增幅 `candidates` | `guitar_1/19_attacks`、`guitar_2/22_edges`、`23_fine` |
| 分開靠近的頻率 `separate` | `guitar_1/20_fine`、`guitar_2/28_fit` |
| 手部截圖 `hands` | `guitar_1/11_hands`、`guitar_2/09_hands_sheet` |
| 收音時間 `note_end`、草稿檢查 `check` | `guitar_1/30_build_verify`、`guitar_2/25_ends`，以及用證據包重跑時 agent 重寫三次的查證程式 |

原程式的固定門檻已改成依錄音自動調整；「候選音」的計分是整合時新寫的。

## 成本實測

同一段 10 秒真實吉他，`gpt-6.3-astra`、effort high，依官方公開價估算。各跑一次，前兩列為從零開始的兩次。

| 做法 | LLM 呼叫 | 費用 | 與第一次的 30 個音比對 |
|---|---|---|---|
| 從零開始，第一次 | 約 35 | $1.94 | 基準 |
| 從零開始，第二次 | 約 35 | $2.11 | 30／30 |
| 給證據包 | 6 | $0.46 | 30／30 |
| 證據直接附在訊息裡，加上 `check` | 5 | $0.42 | 30／30 |

工具的門檻就是看著這段調整的。之後用同一首歌的另一段（原影片 60–85 秒，有換到高把位）再跑一次，做法同最後一列：

| 片段 | LLM 呼叫 | 時間 | 費用 | 音數 | 每個音的費用 |
|---|---|---|---|---|---|
| 10 秒 | 5 | 78 秒 | $0.42 | 30 | 約 $0.014 |
| 25 秒 | 6 | 219 秒 | $1.02 | 150 | 約 $0.007 |

- 每 10 秒的費用沒有因為片段變長而下降，都是約 $0.41；每個音較便宜，是因為這段的音密集很多。
- 150 個音中有 143 個和本機 Basic Pitch 的音高、時間相同（相差 80 ms 內）。這只是兩種做法的一致程度，不是準確率。
- agent 自己把 14 個音標為沒把握。
- 這次把手部截圖切成幾張再附上，避免整張圖太高被縮小；切圖不在 `pack` 的功能內。

換一首歌的費用和準確度都還沒測。

## 限制

- 候選音包含許多泛音和共振，必須由人或 agent 判斷，不能直接當成譜。
- `check` 只標出明顯不對的音，沒被標記不代表是對的，多寫的共振音也可能通過。
- 收音時間是估計值：真實片段與 agent 的估計相差中位 17.5 ms，合成音誤差中位 35 ms，但少數長延音會差到數百毫秒。
- 只在同一首歌的兩段真實錄音上試過，而且都沒有標準答案。
