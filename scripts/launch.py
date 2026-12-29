"""一鍵啟動：第一次會建立 .venv 並安裝依賴，之後直接開啟。只使用標準函式庫。"""

from __future__ import annotations

import hashlib
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
PY = VENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
BASIC_PITCH = "basic-pitch==0.4.0"


def pip(*args: str) -> bool:
    return subprocess.run([str(PY), "-m", "pip", "install", "--disable-pip-version-check", "-q", *args]).returncode == 0


def digest(*names: str) -> str:
    return hashlib.sha256(b"".join((ROOT / n).read_bytes() for n in names)).hexdigest()


def ask(question: str) -> bool:
    if not sys.stdin.isatty():
        return True
    return input(f"{question} [Y/n] ").strip().lower() not in ("n", "no")


def main() -> int:
    if not (3, 11) <= sys.version_info[:2] <= (3, 14):
        print(f"需要 Python 3.11 到 3.14，目前是 {sys.version.split()[0]}。請到 python.org 安裝後再試一次。")
        return 1
    args = sys.argv[1:]
    if not PY.exists():
        print("第一次啟動：在專案資料夾建立獨立的 Python 環境（.venv）")
        venv.create(VENV, with_pip=True)

    stamp, want = VENV / "core.stamp", digest("requirements.txt")
    if not stamp.exists() or stamp.read_text() != want:
        print("安裝主程式需要的套件（約 110 MB，含 FFmpeg），需要網路，請稍候……")
        if not pip("-r", str(ROOT / "requirements.txt")):
            print("安裝失敗。請確認網路後重新執行，已完成的部分不會重來。")
            return 1
        stamp.write_text(want)

    stamp, want = VENV / "transcribe.stamp", digest("requirements-transcribe.txt") + BASIC_PITCH
    if "--with-transcribe" in args:
        args.remove("--with-transcribe")
        stamp.unlink(missing_ok=True)
    if not stamp.exists():
        print("\n本機轉譜（可不裝）：\n  onnxruntime       CPU 推論引擎，約 20 MB\n"
              "  basic-pitch 權重  Spotify，Apache-2.0，不到 1 MB\n"
              "不裝也能用手動接力、編輯、修錄音和匯出。日後可執行 start.bat --with-transcribe 補裝。")
        if ask("現在安裝嗎？"):
            if pip("-r", str(ROOT / "requirements-transcribe.txt")) and pip("--no-deps", BASIC_PITCH):
                stamp.write_text(want)
            else:
                print("本機轉譜安裝失敗，其他功能照常可用。下次啟動會再問一次。")
        else:
            stamp.write_text("skipped")

    return subprocess.run([str(PY), "-m", "music_agent", *args], cwd=ROOT).returncode


if __name__ == "__main__":
    sys.exit(main())
