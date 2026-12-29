"""啟動點：開一個桌面視窗。沒有視窗元件時退回 Edge / Chrome 的 App 視窗，再退回瀏覽器分頁。"""

from __future__ import annotations

import argparse
import json
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

HOST = "127.0.0.1"
PORT = 8765
TITLE = "Music Agent"


def running(port: int) -> bool:
    """同一個連接埠上是不是已經有一份 Music Agent。"""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://{HOST}:{port}/api/ping", timeout=0.5) as r:
            return json.load(r).get("app") == "music-agent"
    except (OSError, ValueError):
        return False


def free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex((HOST, port)) != 0


def serve(port: int):
    import uvicorn

    from .server import create_app

    app = create_app()
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            return server, thread, app
        if not thread.is_alive():
            break
        time.sleep(0.05)
    raise SystemExit("本機服務啟動失敗，請查看上方訊息")


def picker(window):
    """系統選檔視窗。由後端呼叫，不經 pywebview 的 JS 橋接（它需要 eval，會被內容安全政策擋下）。"""
    import webview

    def pick(kind: str) -> str | None:
        types = ("WAV 錄音 (*.wav)",) if kind == "mix" else ("影音檔 (*.wav;*.mp3;*.mp4)",)
        found = window.create_file_dialog(webview.FileDialog.OPEN, file_types=types)
        return found[0] if found else None

    return pick


def open_window(url: str, app=None) -> bool:
    try:
        import webview
    except ImportError:
        return False
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
        window = webview.create_window(
            TITLE, url, width=1360, height=880, min_size=(980, 640), background_color="#0a0a0a"
        )
        if app is not None:
            app.state.pick_file = picker(window)
        webview.start(private_mode=False, storage_path=str(_storage()))
        return True
    except Exception as e:  # 缺少 WebView2 等系統元件
        if app is not None:
            app.state.pick_file = None
        print(f"無法開啟桌面視窗（{e}），改用瀏覽器。", file=sys.stderr)
        return False


def _storage() -> Path:
    from .storage import default_root

    path = default_root() / "webview"
    path.mkdir(parents=True, exist_ok=True)
    return path


def open_browser(url: str) -> None:
    names = ["msedge", "chrome", "google-chrome", "chromium"]
    guesses = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]
    exe = next((p for n in names if (p := shutil.which(n))), None) or next((g for g in guesses if Path(g).exists()), None)
    if exe:
        subprocess.Popen([exe, f"--app={url}", "--window-size=1360,880"])
    else:
        webbrowser.open(url)


def main() -> None:
    ap = argparse.ArgumentParser(prog="music_agent", description="吉他抓譜與錄音後製")
    ap.add_argument("--browser", action="store_true", help="用瀏覽器開啟，不開桌面視窗")
    ap.add_argument("--no-open", action="store_true", help="只啟動本機服務")
    ap.add_argument("--port", type=int, default=PORT)
    args = ap.parse_args()

    port, server, app = args.port, None, None
    if not running(port):
        while not free(port):
            port += 1
        server, thread, app = serve(port)
    url = f"http://{HOST}:{port}/"
    print(f"Music Agent 執行中：{url}")

    if not (args.browser or args.no_open) and open_window(url, app):
        if server:
            server.should_exit = True
            thread.join(timeout=5)
        return
    if not args.no_open:
        open_browser(url)
    if server:
        print("關閉這個視窗或按 Ctrl+C 即可結束。")
        try:
            while thread.is_alive():
                thread.join(1)
        except KeyboardInterrupt:
            server.should_exit = True
            thread.join(timeout=5)


if __name__ == "__main__":
    main()
