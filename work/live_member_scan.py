import sys, io, json, threading
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

LOG = Path("work/live_member_log.txt")
handle = LOG.open("w", encoding="utf-8")
class Tee(io.TextIOBase):
    def write(self, text):
        handle.write(text); handle.flush()
        return len(text)
sys.stdout = Tee()
sys.stderr = sys.stdout

from nsh_tool.screen_scanner import LiveScanner, member_payload

FORCE = "--force" in sys.argv
SNAPSHOT = Path("work/live_members.json")

# 名单一天抓一次就够：先查有没有当天的完整快照，有就直接复用，不再让用户切回成员页。
if SNAPSHOT.exists() and not FORCE:
    try:
        cached = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    except Exception:
        cached = {}
    stamp = str(cached.get("scanned_at", ""))[:10]
    if cached.get("complete") and stamp == datetime.now().strftime("%Y-%m-%d"):
        print("今天 %s 已抓过成员名单（%d 人，complete=True），本次跳过。" % (
            cached.get("scanned_at"), len(cached.get("members") or [])))
        print("确需重抓请加参数：python work\\live_member_scan.py --force")
        raise SystemExit(0)

print("elevated scan start")
frames = Path("work/live_frames")
stop = threading.Event()
scanner = LiveScanner(frame_dir=frames, stop_event=stop, progress=lambda m: print(m, flush=True))
scan = scanner.scan_members()
out = member_payload(scan)
out["scanned_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
print("RESULT count=%s declared=%s online=%s capacity=%s complete=%s" % (
    len(scan.members), scan.declared_total, scan.online_count, scan.capacity, scan.complete))
print("warnings:", scan.warnings)
print("names:", "、".join(m.name for m in scan.members))

# 抓不全时不要覆盖上一次的完整名单，另存 partial 供排查。
target = SNAPSHOT if scan.complete else Path("work/live_members.partial.json")
target.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print("saved", target)
