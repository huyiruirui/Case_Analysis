# -*- coding: utf-8 -*-
"""热重载开发启动器：监视项目 .py 文件，自动重启 node_viewer_server.py。

用法：python dev_server.py
或双击 启动服务器.bat
"""
from __future__ import annotations

import subprocess
import sys
import time
import webbrowser
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
SERVER_SCRIPT = PROJECT_DIR / "node_viewer_server.py"
WATCH_EXTS = {".py", ".json", ".js", ".html", ".css"}
SERVER_URL = "http://127.0.0.1:18765"

# 排除虚拟环境和缓存目录
EXCLUDE_DIRS = {".venv", "__pycache__", ".paddlex_cache", ".paddle_home", "results", "archived"}


def get_watched_files() -> dict[Path, float]:
    mtimes: dict[Path, float] = {}
    for ext in WATCH_EXTS:
        for f in PROJECT_DIR.rglob(f"*{ext}"):   # rglob 递归覆盖子目录
            if not any(part in EXCLUDE_DIRS for part in f.parts):
                try:
                    mtimes[f] = f.stat().st_mtime
                except OSError:
                    pass
    return mtimes


def start_server() -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, str(SERVER_SCRIPT)],
        cwd=str(PROJECT_DIR),
    )


def main() -> None:
    print(f"[dev_server] 启动服务器 → {SERVER_URL}")
    proc = start_server()
    mtimes = get_watched_files()

    time.sleep(1.5)
    webbrowser.open_new_tab(SERVER_URL)

    try:
        while True:
            time.sleep(1.5)
            new_mtimes = get_watched_files()
            changed = [
                f.name for f, mtime in new_mtimes.items()
                if mtimes.get(f) != mtime
            ] + [
                f.name for f in mtimes if f not in new_mtimes
            ]
            if changed:
                print(f"[dev_server] 文件变更：{', '.join(changed)}  → 重启服务器")
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                proc = start_server()
                mtimes = new_mtimes
                print(f"[dev_server] 服务器已重启，请刷新浏览器或等待自动刷新")
    except KeyboardInterrupt:
        print("\n[dev_server] 停止")
        proc.terminate()


if __name__ == "__main__":
    main()
