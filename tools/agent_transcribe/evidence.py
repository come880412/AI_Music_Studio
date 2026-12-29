"""採譜證據工具：把 Codex agent 自己寫過的分析程式整理成一支可重複使用的工具。

只量測、不下結論。輸出給人或 agent 判讀，不使用採譜模型，也不連網。

  python tools/agent_transcribe/evidence.py pack   clip.mp4 -o out --capo 2 [--left X,Y,W,H --right X,Y,W,H]
  python tools/agent_transcribe/evidence.py peaks  clip.mp4 500 989 --window 100
  python tools/agent_transcribe/evidence.py track  clip.mp4 1580 2220 --freqs 185,220,329,370
  python tools/agent_transcribe/evidence.py check  clip.mp4 draft.txt --capo 2 -o result.json

每個函式的說明都註明取自 originals/ 的哪一支程式。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

try:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from music_agent.media import ffmpeg_exe
except (ImportError, IndexError):  # 單獨複製到別的資料夾（例如 agent 的工作目錄）時
    def ffmpeg_exe() -> str:
        return shutil.which("ffmpeg") or sys.exit("找不到 FFmpeg")

SR = 44100
TUNING = [40, 45, 50, 55, 59, 64]  # 第 6 弦到第 1 弦
NAMES = "C C# D D# E F F# G G# A A# B".split()


def hz(midi: float) -> float:
    return 440 * 2 ** ((midi - 69) / 12)


def name(midi: int) -> str:
    return f"{NAMES[midi % 12]}{midi // 12 - 1}"


def db(v):
    return 20 * np.log10(np.abs(v) + 1e-10)


def load(path: Path) -> np.ndarray:
    """影片或音檔 → 44.1 kHz 單聲道。（guitar_1/06_base）"""
    r = subprocess.run([ffmpeg_exe(), "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                       capture_output=True)
    if r.returncode or not r.stdout:
        raise SystemExit(f"讀不到聲音：{r.stderr.decode(errors='replace').strip()[:300]}")
    return np.frombuffer(r.stdout, np.float32).astype(float)


def segment(x: np.ndarray, start_ms: float, length_ms: float) -> np.ndarray:
    a, n = round(start_ms * SR / 1000), max(8, round(length_ms * SR / 1000))
    out = np.zeros(n)
    lo, hi = max(0, a), min(len(x), a + n)
    if hi > lo:
        out[lo - a : hi - a] = x[lo:hi]
    return out


def spectrum(x: np.ndarray, start_ms: float, length_ms: float, n: int = 32768) -> np.ndarray:
    y = segment(x, start_ms, length_ms)
    return np.abs(np.fft.rfft(y * np.hanning(len(y)), max(n, len(y)))) * 4 / len(y)


def peaks(x: np.ndarray, start_ms: float, length_ms: float, lo: float = 70, hi: float = 6000, n: int = 32768):
    """頻譜峰值，以拋物線內插求精確頻率，由強到弱。（guitar_1/06_base、guitar_2/05_spec）"""
    s = spectrum(x, start_ms, length_ms, n)
    i = np.where((s[1:-1] > s[:-2]) & (s[1:-1] >= s[2:]))[0] + 1
    f = i * SR / n
    i = i[(f >= lo) & (f <= hi)]
    i = i[np.argsort(-s[i])]
    d = (s[i - 1] - s[i + 1]) / (s[i - 1] + s[i + 1] - 2 * s[i]) / 2
    return np.column_stack([(i + d) * SR / n, db(s[i])])


def onsets(x: np.ndarray, sensitivity: float = 1.0) -> list[dict]:
    """撥弦瞬間：短窗頻譜在 10 ms 內的增加量。（guitar_1/10_flux、guitar_2/07_attack）

    原程式的門檻是針對那段錄音手調的，這裡改成和前後 0.6 秒的中位數及全段峰值比較。
    """
    hop, win = 2, round(SR * 0.016)
    t = np.arange(0, len(x) / SR * 1000, hop)
    y = np.pad(x, (win // 2, win))
    frames = np.lib.stride_tricks.sliding_window_view(y, win)[np.minimum((t * SR / 1000).astype(int), len(y) - win)]
    s = np.abs(np.fft.rfft(frames * np.hanning(win), 1024)) * 4 / win
    f = np.fft.rfftfreq(1024, 1 / SR)
    rise = np.maximum(s[5:] - s[:-5], 0)
    strength = np.zeros(len(t))
    for lo in (500, 2000):  # 高頻對撥弦瞬態敏感，不受延音影響
        flux = np.r_[np.zeros(5), rise[:, f >= lo].sum(1)]
        strength += flux / (np.percentile(flux, 99.5) + 1e-12) / 2
    near, wide = 42 // hop, 300 // hop
    out = []
    if db(np.sqrt(np.mean(segment(x, 0, 60) ** 2))) > -50:
        out.append({"ms": 0, "strength": None, "note": "片段開始時已在發聲"})
    for i in range(len(t)):
        a, b = max(0, i - near), i + near + 1
        floor = np.median(strength[max(0, i - wide) : i + wide])
        if strength[i] == strength[a:b].max() and strength[i] > max(0.12, 4 * floor) / sensitivity:
            if (t[i] < 40 and out) or t[i] > t[-1] - 40:
                continue  # 片頭已記錄；片尾是檔案截斷造成的
            out.append({"ms": int(t[i]), "strength": round(float(strength[i]), 2)})
    return out


def candidates(x: np.ndarray, t: float, prev: float, nxt: float, lo: int, hi: int, top: int = 8) -> list[dict]:
    """起音前後各音高的泛音增幅。（guitar_1/19_attacks、guitar_2/22_edges、23_fine）

    只看「撥弦後變強」的泛音，所以延音不會被當成新的音。
    """
    after = max(40, min(180, nxt - t - 15))
    before = max(30, min(120, t - prev - 15))
    pk = peaks(x, t + 8, after)
    pre = spectrum(x, t - 10 - before, before)
    rows = []
    for m in range(lo, hi + 1):
        f0, hits = hz(m), []
        for k in range(1, 9):
            f = k * f0
            if f > 5000:
                break
            near = pk[np.abs(pk[:, 0] - f) < max(4, f * 0.012)]
            if not len(near) or near[0, 1] < -66:
                continue
            j = round(near[0, 0] * 32768 / SR)
            gain = near[0, 1] - db(pre[max(0, j - 2) : j + 3].max())
            hits.append((k, near[0, 1], min(40.0, gain) if t > 20 else 40.0))
        present, base = {h[0] for h in hits}, next((h for h in hits if h[0] == 1), None)
        if base is None and (m >= 50 or 2 not in present):
            continue  # 只有低音弦的基頻可能弱到量不到
        rising = [h for h in hits if h[2] > 3]
        ks = {h[0] for h in rising}
        # 弦還在響時重撥，可能只有基頻變強，或只有高次泛音變強，兩種都要保留。
        if not (len(rising) >= 3 or (len(rising) >= 2 and ks & {1, 2}) or (base and base[2] > 8)):
            continue
        score = sum((level + 66) * min(gain, 20) / 20 / k**0.5 for k, level, gain in rising)
        rows.append({
            "midi": m, "name": name(m), "score": round(score, 1), "rising_partials": sorted(ks),
            "fundamental_db": round(base[1]) if base else None,
            "fundamental_gain_db": round(base[2]) if base else None,
        })
    rows.sort(key=lambda r: -r["score"])
    kept: list[dict] = []
    for r in rows:
        if any(abs(r["midi"] - q["midi"]) == 1 for q in kept):
            continue  # 同一個峰落在相鄰半音
        lower = [q["name"] for q in kept if r["midi"] - q["midi"] in (12, 19, 24, 28, 31)]
        if lower:
            r["may_be_partial_of"] = lower
        kept.append(r)
    return kept[:top]


def separate(x: np.ndarray, t: float, freqs: list[float], window: float = 85) -> np.ndarray:
    """最小平方法同時擬合多個頻率，分開靠得很近的聲音。回傳複數振幅。（guitar_1/20_fine、guitar_2/28_fit）"""
    c, k = round(t * SR / 1000), round(window * SR / 2000)
    i = np.arange(max(0, c - k), min(len(x), c + k))
    if len(i) < 2 * len(freqs) + 8:
        return np.zeros(len(freqs), complex)
    w = np.hanning(len(i))[:, None]
    basis = np.exp(2j * np.pi * np.outer(i, freqs) / SR)
    a = np.column_stack([basis.real, -basis.imag]) * w
    r = np.linalg.lstsq(a, x[i] * w[:, 0], rcond=1e-5)[0]
    return r[: len(freqs)] + 1j * r[len(freqs) :]


def hands(path: Path, times: list[int], boxes: dict[str, str], out: Path, after_ms: int = 60, width: int = 240) -> list[dict]:
    """每次起音後一格的手部截圖，排成一張圖。（guitar_1/11_hands、guitar_2/09_hands_sheet）

    裁切範圍依鏡位而定，必須自己指定；原程式的座標只適用於那支影片。
    """
    done = []
    for side, box in boxes.items():
        px, py, w, h = (int(v) for v in box.split(","))
        cols, rows = 6, -(-len(times) // 6)
        parts = []
        for t in times:
            r = subprocess.run(
                [ffmpeg_exe(), "-v", "error", "-ss", f"{(t + after_ms) / 1000:.3f}", "-i", str(path), "-frames:v", "1",
                 "-vf", f"crop={w}:{h}:{px}:{py},scale={width}:-2", "-f", "image2pipe", "-c:v", "png", "-"], capture_output=True)
            if r.returncode or not r.stdout:
                break  # 片尾之後沒有畫面
            parts.append(r.stdout)
        if not parts:
            raise SystemExit("擷取不到畫面，請檢查裁切範圍或影片")
        target = out / f"hands_{side}.jpg"
        subprocess.run([ffmpeg_exe(), "-v", "error", "-y", "-f", "image2pipe", "-c:v", "png", "-i", "-",
                        "-vf", f"tile={cols}x{rows}:padding=4", "-frames:v", "1", "-q:v", "2", str(target)],
                       input=b"".join(parts), check=True)
        done.append({"file": target.name, "columns": cols, "order_ms": times[: len(parts)], "frame_offset_ms": after_ms})
    return done


def levels(x: np.ndarray, freqs: np.ndarray, times: np.ndarray, window: float = 60) -> np.ndarray:
    """各頻率在各時間點的強度（dB），時間為視窗中心。"""
    n = round(window * SR / 1000)
    bank = np.exp(-2j * np.pi * np.outer(freqs, np.arange(n)) / SR) * np.hanning(n) * 4 / n
    return db(bank @ np.stack([segment(x, t - window / 2, window) for t in times], 1))


def note_end(x: np.ndarray, start: int, midi: int, limit: int, others: set[int] = frozenset()) -> int:
    """估算收音時間：泛音一起驟降，或衰減到聽不見；都沒有就到 limit。（guitar_2/25_ends）"""
    times = np.arange(start + 50, limit - 20, 10)
    freqs = hz(midi) * np.arange(1, 9)
    freqs = freqs[freqs < 5000]
    if len(times) < 8:
        return limit
    # 和其他音重疊的泛音會互相遮住，只看這個音獨有的；全部重疊時才退回全看。
    shared = np.array([hz(m) * k for m in others for k in range(1, 13)] or [0.0])
    own = np.array([f for f in freqs if np.abs(shared - f).min() > max(14, f * 0.012)])
    v = levels(x, own if len(own) else freqs, times)
    v = np.maximum(v[v[:, :4].max(1) > -62], -75)
    if not len(v):
        return limit
    drop = np.median(v[:, :-6] - v[:, 6:], axis=0)
    hit = np.flatnonzero((drop > 9) & (np.median(v[:, :1] - v[:, 6:], axis=0) > 9))
    if len(hit):
        i = hit[0]
        while i + 1 < len(drop) and drop[i + 1] > drop[i]:
            i += 1
        return int(times[i + 3])
    gone = np.flatnonzero((v <= -66).all(0))
    return int(times[gone[0]]) if len(gone) else limit


def parse_draft(text: str, capo: int) -> tuple[list[dict], list[str]]:
    """草稿格式：每行「毫秒 弦.格 弦.格」，弦格後加 ? 代表沒把握；# 開頭是疑慮說明。"""
    notes, doubts = [], []
    for no, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if line.startswith("#"):
            doubts.append(line.lstrip("# "))
        elif line:
            try:
                t, *cells = line.split()
                for c in cells:
                    s, f = c.rstrip("?").split(".")
                    if not 1 <= int(s) <= 6 or int(f) < 0:
                        raise ValueError
                    notes.append({"start_ms": int(t), "string": int(s), "fret": int(f),
                                  "midi": TUNING[6 - int(s)] + capo + int(f), "review": c.endswith("?")})
                if not cells or len({c.split(".")[0] for c in cells}) < len(cells):
                    raise ValueError  # 沒有音，或同一條弦寫了兩次
            except ValueError:
                raise SystemExit(f"草稿第 {no} 行看不懂：{line}") from None
    return sorted(notes, key=lambda n: n["start_ms"]), doubts


def check(x: np.ndarray, notes: list[dict]) -> list[str]:
    """逐音補上收音時間與量測依據，並列出可疑之處。（guitar_1/30_build_verify）"""
    end, report = round(len(x) / SR * 1000), []
    times = sorted({n["start_ms"] for n in notes})
    for t in times:
        group = [n for n in notes if n["start_ms"] == t]
        prev = max((u for u in times if u < t), default=-200)
        nxt = min((u for u in times if u > t), default=end)
        after = max(40, min(180, nxt - t - 15))
        before = max(30, min(120, t - prev - 15))
        found = []
        for n in group:
            f = hz(n["midi"]) * np.arange(1, 9)
            f = f[f < 5000]
            now = levels(x, f, np.array([t + 8 + after / 2]), after)[:, 0]
            old = levels(x, f, np.array([t - 10 - before / 2]), before)[:, 0] if t > 20 else np.full(len(f), -99.0)
            gain = np.minimum(now - old, 40)
            up = [int(k + 1) for k in np.flatnonzero((gain > 3) & (now > -66))]
            later = [m["start_ms"] for m in notes if m["start_ms"] > t and (m["string"] == n["string"] or m["midi"] == n["midi"])]
            limit = min(later, default=end)
            around = {m["midi"] for m in notes if t - 2000 < m["start_ms"] < limit} - {n["midi"]}
            n["end_ms"] = note_end(x, t, n["midi"], limit, around)
            heard = int((now > -60).sum())
            weak = heard < 3 or not up or (len(up) < 2 and gain[0] < 8)
            n["confidence"] = 0.5 if n.pop("review") or weak else 0.9
            n["evidence"] = f"基頻{gain[0]:+.0f}dB，變強的泛音 {','.join(map(str, up)) or '無'}"
            found.append(f"{n['string']}.{n['fret']} {name(n['midi'])} {gain[0]:+.0f}dB 泛音{','.join(map(str, up)) or '無'} 止{n['end_ms']}"
                         + (" <-錄音裡幾乎沒有這個音" if heard < 3 else " <-沒有明顯變強" if weak else ""))
        report.append(f"{t:>6} " + " | ".join(found))
    return report


def pack(path: Path, out: Path, capo: int, boxes: dict[str, str]) -> list[dict]:
    x = load(path)
    out.mkdir(parents=True, exist_ok=True)
    marks = onsets(x)
    times, end = [m["ms"] for m in marks], round(len(x) / SR * 1000)
    for i, m in enumerate(marks):
        m["candidates"] = candidates(x, m["ms"], times[i - 1] if i else -200, times[i + 1] if i + 1 < len(times) else end,
                                     min(TUNING) + capo, max(TUNING) + 20)
    faint = [m for m in onsets(x, 2.5) if m["strength"] and all(abs(m["ms"] - t) > 60 for t in times)]
    faint = sorted(sorted(faint, key=lambda m: -m["strength"])[:8], key=lambda m: m["ms"])
    lines = ["# 起音與候選音（量測值，不是採譜結果）", "", "格數從 Capo 算起。增幅是撥弦後基頻比撥弦前增加的 dB；? 表示可能只是泛音。", ""]
    for m in marks:
        cells = [f"{c['name']}({c['score']:.0f}{',%+d' % c['fundamental_gain_db'] if c['fundamental_gain_db'] is not None else ''}"
                 f"{',?' if 'may_be_partial_of' in c else ''})" for c in m["candidates"]]
        lines.append(f"{m['ms']:>6} ms  {'  '.join(cells) or '沒有明確音高'}")
    if faint:
        lines += ["", "更弱、未列入的起音（強度；多半是雜音或換指聲）：" + "、".join(f"{m['ms']}({m['strength']})" for m in faint)]
    for h in hands(path, times, boxes, out):
        lines += ["", f"{h['file']}：每列 {h['columns']} 格，由左到右、由上到下是起音後 {h['frame_offset_ms']} ms 的畫面，"
                      f"對應起音 {'、'.join(map(str, h['order_ms']))} ms"]
    (out / "evidence.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return marks


def main() -> int:
    ap = argparse.ArgumentParser(description="採譜證據工具（只量測，不下結論）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack", help="一次產生起音、候選音與手部截圖")
    p.add_argument("clip", type=Path)
    p.add_argument("-o", "--out", type=Path, required=True)
    p.add_argument("--capo", type=int, default=0)
    p.add_argument("--left", help="左手裁切範圍 X,Y,W,H")
    p.add_argument("--right", help="右手裁切範圍 X,Y,W,H")
    p = sub.add_parser("peaks", help="列出指定時間最強的頻率")
    p.add_argument("clip", type=Path)
    p.add_argument("ms", type=float, nargs="+")
    p.add_argument("--top", type=int, default=10)
    p = sub.add_parser("track", help="分開計算多個頻率隨時間的強弱")
    p.add_argument("clip", type=Path)
    p.add_argument("start", type=int)
    p.add_argument("end", type=int)
    p.add_argument("--freqs", required=True)
    p.add_argument("--step", type=int, default=20)
    p = sub.add_parser("check", help="由精簡草稿算出收音時間與依據，寫出 result.json 並檢查")
    p.add_argument("clip", type=Path)
    p.add_argument("draft", type=Path)
    p.add_argument("--capo", type=int, default=0)
    p.add_argument("-o", "--out", type=Path, default=Path("result.json"))
    a = ap.parse_args()

    if a.cmd == "pack":
        boxes = {k: v for k, v in (("left", a.left), ("right", a.right)) if v}
        marks = pack(a.clip, a.out, a.capo, boxes)
        print(f"{len(marks)} 次起音，已寫到 {a.out}")
        return 0
    x = load(a.clip)
    if a.cmd == "peaks":
        for t in a.ms:
            rows = peaks(x, t, 100)[: a.top]
            print(f"{t:6.0f}", " ".join(f"{f:.0f}{name(round(69 + 12 * np.log2(f / 440)))}:{v:.0f}" for f, v in rows))
    elif a.cmd == "track":
        freqs = [float(v) for v in a.freqs.split(",")]
        print("    ms", " ".join(f"{f:6.0f}" for f in freqs))
        for t in range(a.start, a.end, a.step):
            print(f"{t:6d}", " ".join(f"{v:6.0f}" for v in db(separate(x, t, freqs))))
    else:
        notes, doubts = parse_draft(a.draft.read_text("utf-8"), a.capo)
        print("\n".join(check(x, notes)))
        a.out.write_text(json.dumps({"notes": notes, "doubts": doubts}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{len(notes)} 個音已寫入 {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
