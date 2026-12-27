"""实机抓取三组战报榜单（需要管理员权限运行）。

用法（普通终端里以管理员身份启动）：
    Start-Process python -Verb RunAs -ArgumentList 'work\\live_battle_scan.py' `
        -WorkingDirectory <项目根目录> -WindowStyle Hidden
结果：work/live_battle.json、work/live_battle_log.txt
"""
from __future__ import annotations

import io
import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

LOG = ROOT / "work" / "live_battle_log.txt"
handle = LOG.open("w", encoding="utf-8")


class Tee(io.TextIOBase):
    def write(self, text: str) -> int:
        handle.write(text)
        handle.flush()
        return len(text)


sys.stdout = Tee()
sys.stderr = sys.stdout

from nsh_tool.screen_scanner import LiveScanner, battle_payload  # noqa: E402


def main() -> None:
    print("elevated battle scan start", flush=True)
    stop = threading.Event()
    scanner = LiveScanner(
        frame_dir=ROOT / "work" / "battle_frames",
        stop_event=stop,
        progress=lambda message: print(message, flush=True),
    )
    scan = scanner.scan_battle()
    payload = battle_payload(scan)
    target = ROOT / "work" / ("live_battle.json" if scan.complete else "live_battle.partial.json")
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        "RESULT rows=%s complete=%s counts=%s"
        % (len(scan.war_rows), scan.complete, scan.mode_counts),
        flush=True,
    )
    print("warnings:", scan.warnings, flush=True)
    print("saved", target, flush=True)


if __name__ == "__main__":
    main()
