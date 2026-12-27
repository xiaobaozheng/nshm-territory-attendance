from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from statistics import median

import mss
import numpy as np
from PIL import Image

from .models import Member, ParsedTable, WarRow
from .normalize import (
    clean_text,
    display_name,
    fuzzy_score,
    is_missing,
    match_key,
    normalize_school,
    parse_days_ago,
    parse_int,
)
from .ocr_tables import parse_battle_screenshot, parse_member_screenshot


F8 = 0x77

BOTTOM_PHRASES = (
    "已经到底",
    "到底了",
    "到底部",
    "到底",
    "没有更多",
    "无更多",
    "已显示全部",
    "已加载全部",
    "已全部加载",
)

# 榜单底部“本人排名”悬浮栏与真正表格行的纵向距离，判定时留一点余量。
_PANEL_BAND = 30.0


class ScannerError(RuntimeError):
    pass


def _parsed_rank(row: dict) -> int | None:
    if row.get("rank_inferred"):
        return None
    rank = parse_int(row.get("rank"))
    if rank is None or rank <= 0:
        return None
    return rank


def _fixed_panel_y(tables: list[ParsedTable]) -> float | None:
    """定位页面底部固定的“本人排名”栏。

    这一条不随列表滚动，永远停在页面底部；榜内数据行则会随拖动上下移动。
    因此“几乎每帧都出现在同一高度”的那一行就是它。没上榜时这里显示占位符
    （00 / 玩家名字七个字），上榜后显示自己的名次，两种情况位置都一样。
    """
    usable = [table for table in tables if table.raw_text]
    if len(usable) < 4:
        return None
    frames: Counter = Counter()
    offsets: dict[int, list[float]] = {}
    for table in usable:
        tokens = table.raw_text
        height = max(
            float(item.get("y", 0)) + float(item.get("height", 0)) for item in tokens
        )
        seen: set[int] = set()
        for item in tokens:
            center = float(item.get("y", 0)) + float(item.get("height", 0)) / 2
            if center < height * 0.75:
                continue
            bucket = round(center / 6)
            seen.add(bucket)
            offsets.setdefault(bucket, []).append(center)
        for bucket in seen:
            frames[bucket] += 1
    if not frames:
        return None
    bucket, hits = frames.most_common(1)[0]
    if hits < max(4, len(usable) * 0.8):
        return None
    values = sorted(offsets[bucket])
    return values[len(values) // 2]


def _thumb_from_region(region: np.ndarray, top: float) -> tuple[float, float] | None:
    """在给定的竖条区域里找滚动条滑块，返回它在整幅画面里的上下边界。"""
    mask = region >= 165
    if not mask.size:
        return None
    # 滑块是一条 5~8 像素宽的竖条；表格边框只有 1~2 像素，用“连续亮段宽度”区分。
    runs = np.zeros(mask.shape[0], dtype=bool)
    for index in range(mask.shape[0]):
        row = mask[index]
        if not row.any():
            continue
        padded = np.concatenate(([False], row, [False]))
        edges = np.flatnonzero(padded[1:] != padded[:-1])
        if len(edges) < 2:
            continue
        widths = edges[1::2] - edges[0::2]
        # 滑块 5~8 像素宽；表格边框 1~2 像素，底部“本人”栏的光带 20+ 像素，都排除。
        if 3 <= widths.max() <= 14:
            runs[index] = True
    rows = np.flatnonzero(runs)
    if len(rows) < 25:
        return None
    # 只认最长的一段连续亮条，零星的亮像素（按钮、分隔线）不算。
    breaks = np.flatnonzero(np.diff(rows) > 1)
    segments = np.split(rows, breaks + 1)
    longest = max(segments, key=len)
    if len(longest) < 25:
        return None
    return float(top + longest[0]), float(top + longest[-1])


def _scrollbar_thumb(image: Image.Image, panel_y: float | None) -> tuple[float, float] | None:
    """在画面右侧找榜单滚动条的滑块，返回它的上下边界。

    榜单没有“已经到底”的文字提示，但滚动条滑块会停在轨道最下方，
    这是判断“真的抓完了”最可靠的信号。
    """
    array = np.asarray(image.convert("L"))
    height, width = array.shape
    left, right, top, limit = _scrollbar_ratios(width, height, panel_y)
    if limit - top < 60 or right <= left:
        return None
    return _thumb_from_region(array[top:limit, left:right], top)


def _scrollbar_ratios(
    width: int, height: int, panel_y: float | None
) -> tuple[int, int, int, int]:
    # 滚动条紧贴表格右边缘，避开页面右下角那排按钮。
    left = int(width * 0.9665)
    right = int(width * 0.9775)
    top = int(height * 0.28)
    limit = int(panel_y - 25) if panel_y else int(height * 0.78)
    return left, right, top, limit


def _scrollbar_ratio(image: Image.Image, panel_y: float | None) -> float | None:
    """滑块在轨道里的位置，0=顶部，1=底部。"""
    thumb = _scrollbar_thumb(image, panel_y)
    if thumb is None:
        return None
    height = image.height
    top = height * 0.28
    bottom = (panel_y if panel_y else height * 0.78) - 45
    if bottom - top < 60:
        return None
    return max(0.0, min(1.0, (thumb[1] - top) / (bottom - top)))


def _frame_pairs(table: ParsedTable, panel_y: float | None) -> list[tuple[int, dict]]:
    """一帧里可用的 (排名, 行) 组合。

    去掉页面底部固定的“本人排名”栏，并且要求排名从上到下严格递增：
    滚动动画途中截到的帧会出现重叠行或倒序行，直接丢掉。
    """
    pairs: list[tuple[int, dict]] = []
    last_rank: int | None = None
    for row in table.rows:
        rank = _parsed_rank(row)
        if rank is None:
            continue
        if row.get("clipped"):
            # 被视口切掉一半的行，OCR 经常把名字读歪，宁可从相邻帧补。
            continue
        y = row.get("y")
        if panel_y is not None and isinstance(y, (int, float)) and y >= panel_y - _PANEL_BAND:
            continue
        if last_rank is not None and rank <= last_rank:
            continue
        pairs.append((rank, row))
        last_rank = rank
    return pairs


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top


@dataclass
class CapturedFrame:
    image: Image.Image
    source: Path
    origin_x: int
    origin_y: int


@dataclass
class MemberScan:
    members: list[Member]
    tables: list[ParsedTable]
    online_count: int | None
    declared_total: int | None
    capacity: int | None
    complete: bool
    assumed_complete: bool = False
    warnings: list[str] = field(default_factory=list)


@dataclass
class BattleScan:
    war_rows: list[WarRow]
    tables: list[ParsedTable]
    mode_counts: dict[str, int]
    complete: bool
    mode_complete: dict[str, bool] = field(default_factory=dict)
    mode_failed: dict[str, bool] = field(default_factory=dict)
    assumed_complete: bool = False
    warnings: list[str] = field(default_factory=list)


@dataclass
class LiveScanResult:
    member_scan: MemberScan
    battle_scan: BattleScan


MODE_ORDER = ("strategy", "output", "healing")
MODE_LABELS = {"strategy": "战略", "output": "输出", "healing": "治疗"}


def battle_override_blockers(scan: BattleScan) -> list[str]:
    """返回没有真正抓取成功、因此不能靠人工勾选确认完整的榜单。"""
    return [
        mode
        for mode in MODE_ORDER
        if scan.mode_failed.get(mode) or mode not in scan.mode_counts
    ]


def set_dpi_awareness() -> None:
    """让截图和鼠标坐标使用同一套物理像素。"""
    user32 = ctypes.windll.user32
    try:
        # 失败（例如 Qt 已经设置过）时继续尝试下一档，不要直接 return。
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass
    try:
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
            return
    except (AttributeError, OSError):
        pass
    try:
        user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def _program_name(hwnd: int) -> str:
    pid = wt.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    process = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid.value)
    if not process:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(len(buffer))
        if ctypes.windll.kernel32.QueryFullProcessImageNameW(
            process, 0, buffer, ctypes.byref(size)
        ):
            return buffer.value
    finally:
        ctypes.windll.kernel32.CloseHandle(process)
    return ""


def _process_elevated(pid: int) -> bool | None:
    """判断进程是否以管理员权限运行；查不到时返回 None。"""
    kernel32 = ctypes.windll.kernel32
    advapi = ctypes.windll.advapi32
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        token = wt.HANDLE()
        if not advapi.OpenProcessToken(handle, 0x0008, ctypes.byref(token)):
            return None
        try:
            size = wt.DWORD(0)
            advapi.GetTokenInformation(token, 20, None, 0, ctypes.byref(size))
            buffer = ctypes.create_string_buffer(max(size.value, 4))
            if not advapi.GetTokenInformation(
                token, 20, buffer, size, ctypes.byref(size)
            ):
                return None
            return bool(ctypes.cast(buffer, ctypes.POINTER(wt.DWORD)).contents.value)
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(handle)


def _window_pid(hwnd: int) -> int:
    pid = wt.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _force_foreground(hwnd: int) -> bool:
    """把窗口切到前台；AttachThreadInput 用来绕过 Windows 的前台锁定。"""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    foreground = user32.GetForegroundWindow()
    if foreground == hwnd:
        return True
    current_thread = kernel32.GetCurrentThreadId()
    foreground_thread = (
        user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    )
    attached = False
    if foreground_thread and foreground_thread != current_thread:
        attached = bool(
            user32.AttachThreadInput(foreground_thread, current_thread, True)
        )
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        user32.SetFocus(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(foreground_thread, current_thread, False)
    return user32.GetForegroundWindow() == hwnd


def find_game_window() -> WindowInfo:
    """查找逆水寒 PC 客户端窗口，兼容不同标题版本。"""
    set_dpi_awareness()
    user32 = ctypes.windll.user32
    user32.EnumWindows.restype = wt.BOOL
    result: list[tuple[bool, int, WindowInfo]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if not length:
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, length + 1)
        title_text = title.value.strip()
        program = _program_name(hwnd)
        is_game = "逆水寒" in title_text or program.lower().endswith("\\nshm.exe")
        if not is_game:
            return True
        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        if rect.right - rect.left < 100 or rect.bottom - rect.top < 100:
            return True
        info = WindowInfo(
                hwnd=int(hwnd),
                title=title_text,
                left=int(rect.left),
                top=int(rect.top),
                right=int(rect.right),
                bottom=int(rect.bottom),
            )
        result.append((program.lower().endswith("\\nshm.exe"), info.width * info.height, info))
        return True

    user32.EnumWindows(callback, 0)
    if not result:
        raise ScannerError("没有找到逆水寒手游桌面版窗口，请先启动游戏。")
    result.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return result[0][2]


class ScreenSession:
    """Windows 窗口截图与鼠标输入会话。"""

    def __init__(self, frame_dir: Path):
        self.window = find_game_window()
        game_elevated = _process_elevated(_window_pid(self.window.hwnd))
        ours_elevated = _process_elevated(ctypes.windll.kernel32.GetCurrentProcessId())
        if game_elevated and ours_elevated is False:
            # UIPI：高完整性进程的窗口会丢弃低完整性进程发来的模拟输入。
            raise ScannerError(
                "游戏客户端以管理员权限运行，Windows 会拦截本工具的点击和滚轮。\n\n"
                "请关闭本工具，右键“启动工具.bat”→“以管理员身份运行”；"
                "或在管理员终端里启动本工具后再试。"
            )
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self.frame_dir = frame_dir / stamp
        self.frame_dir.mkdir(parents=True, exist_ok=True)
        self.frame_counter = 0
        self.origin_x = 0
        self.origin_y = 0
        # 滚到底之后会连拍同一屏：内容一致就复用上一帧，不再存 PNG、也不再跑 OCR。
        self._last_thumb: np.ndarray | None = None
        self._last_frame: CapturedFrame | None = None
        self.reused_frames = 0

    def activate(self) -> None:
        user32 = ctypes.windll.user32
        hwnd = self.window.hwnd
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # 仅最小化时 SW_RESTORE，避免还原最大化窗口
        if user32.GetForegroundWindow() != hwnd:
            _force_foreground(hwnd)
            time.sleep(0.3)
        if user32.GetForegroundWindow() != hwnd:
            # Windows 的前台锁定：先模拟一次 ALT 按键，让本进程取得“最近输入”资格。
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x12, 0, 0x0002, 0)
            _force_foreground(hwnd)
            time.sleep(0.3)
        if user32.GetForegroundWindow() != hwnd:
            raise ScannerError(
                "无法把游戏窗口切到前台。请先手动点一下游戏窗口，再重新开始抓取。"
            )
        rect = wt.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            self.window.left = int(rect.left)
            self.window.top = int(rect.top)
            self.window.right = int(rect.right)
            self.window.bottom = int(rect.bottom)

    def capture(self) -> CapturedFrame:
        self.activate()
        screen = self.window
        left = screen.left
        top = screen.top
        right = screen.right
        bottom = screen.bottom
        with mss.mss() as sct:
            monitors = sct.monitors[0]
            right = min(right, monitors["left"] + monitors["width"])
            bottom = min(bottom, monitors["top"] + monitors["height"])
            left = max(monitors["left"], left)
            top = max(monitors["top"], top)
            raw = sct.grab(
                {
                    "left": left,
                    "top": top,
                    "width": max(1, right - left),
                    "height": max(1, bottom - top),
                }
            )
        self.origin_x, self.origin_y = left, top
        image = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        thumb = self._screen_thumb(image)
        reusable = self._reusable_frame(thumb)
        if reusable is not None:
            return reusable
        self.frame_counter += 1
        path = self.frame_dir / f"frame_{self.frame_counter:03d}.png"
        image.save(path)
        frame = CapturedFrame(image=image, source=path, origin_x=left, origin_y=top)
        self._last_thumb = thumb
        self._last_frame = frame
        return frame

    # “还是同一屏”的判定阈值：两张缩略图的平均灰度差（0~255）。
    # 存档里 213 对相邻帧实测：真正的重复帧差 ≤0.03，最小的一次真实翻页是 1.17，
    # 所以 0.6 既能吃掉重复帧，又不会把翻页误判成同屏。
    SAME_SCREEN_TOLERANCE = 0.6

    @staticmethod
    def _screen_thumb(image: Image.Image) -> np.ndarray:
        """把表格区域缩成 64×36 灰度图，作为“这一屏有没有变”的指纹。"""
        width, height = image.size
        box = (
            int(width * 0.05),
            int(height * 0.15),
            int(width * 0.95),
            int(height * 0.85),
        )
        gray = image.crop(box).convert("L").resize((64, 36), Image.BILINEAR)
        return np.asarray(gray, dtype=np.int16)

    def _reusable_frame(self, thumb: np.ndarray) -> CapturedFrame | None:
        """和上一帧几乎一模一样就返回上一帧，省掉一次落盘和一次 OCR。"""
        if self._last_frame is None or self._last_thumb is None:
            return None
        if float(np.abs(thumb - self._last_thumb).mean()) > self.SAME_SCREEN_TOLERANCE:
            return None
        self.reused_frames += 1
        return self._last_frame

    def grab_strip(self, x1: int, y1: int, x2: int, y2: int) -> np.ndarray | None:
        """只抓一条很窄的竖条（不保存 PNG、不切前台），用来判断滚动动画是否结束。

        每次约 5~10 毫秒，可以 20Hz 轮询；千万不要用 capture() 轮询，它会存图。
        坐标与 capture() 返回的截图坐标系一致（左上角为 0,0）。
        """
        if x2 - x1 < 2 or y2 - y1 < 20:
            return None
        try:
            with mss.mss() as sct:
                raw = sct.grab(
                    {
                        "left": self.origin_x + int(x1),
                        "top": self.origin_y + int(y1),
                        "width": x2 - x1,
                        "height": y2 - y1,
                    }
                )
        except Exception:
            return None
        array = np.frombuffer(raw.bgra, dtype=np.uint8).reshape(raw.height, raw.width, 4)
        return array[:, :, :3].mean(axis=2)

    def click(self, x: float, y: float) -> None:
        self.activate()
        screen_x = int(self.origin_x + x)
        screen_y = int(self.origin_y + y)
        user32 = ctypes.windll.user32
        user32.SetCursorPos(screen_x, screen_y)
        time.sleep(0.06)
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
        time.sleep(0.04)
        user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
        time.sleep(0.2)

    def wheel(self, x: float, y: float, steps: int) -> None:
        """steps > 0 向上滚，steps < 0 向下滚。"""
        self.activate()
        screen_x = int(self.origin_x + x)
        screen_y = int(self.origin_y + y)
        user32 = ctypes.windll.user32
        user32.SetCursorPos(screen_x, screen_y)
        time.sleep(0.05)
        delta = int(120 * steps)
        user32.mouse_event(0x0800, 0, 0, ctypes.c_long(delta), 0)  # WHEEL
        time.sleep(0.25)

    def drag(
        self, x1: float, y1: float, x2: float, y2: float, steps: int | None = None
    ) -> None:
        """按住左键拖动，用于移动端移植游戏的列表滚动（滚轮一格会跳十几行）。

        步数按距离自动算（约每 15 像素一步），长距离拖动也不会变成“甩”一下：
        速度太快会带惯性，滚动距离就不可控了。
        """
        if steps is None:
            distance = max(abs(x2 - x1), abs(y2 - y1))
            steps = max(10, min(40, int(round(distance / 15))))
        self.activate()
        user32 = ctypes.windll.user32
        user32.SetCursorPos(int(self.origin_x + x1), int(self.origin_y + y1))
        time.sleep(0.12)
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
        time.sleep(0.08)
        for index in range(1, steps + 1):
            x = x1 + (x2 - x1) * index / steps
            y = y1 + (y2 - y1) * index / steps
            user32.SetCursorPos(int(self.origin_x + x), int(self.origin_y + y))
            time.sleep(0.03)
        time.sleep(0.12)
        user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
        time.sleep(0.3)


class LiveScanner:
    """用屏幕识别和鼠标输入抓取成员页与三组战报页。"""

    MEMBER_LABEL = "成员管理"
    BATTLE_LABEL = "俱乐部数据详情"
    MODE_LABELS = {
        "strategy": "战略",
        "output": "输出",
        "healing": "治疗",
    }
    MODE_ORDER = ("strategy", "output", "healing")
    MODE_FALLBACK_Y = {
        "strategy": 0.238,
        "output": 0.330,
        "healing": 0.408,
    }

    def __init__(
        self,
        *,
        frame_dir: Path,
        stop_event: threading.Event | None = None,
        progress=None,
        cache_dir: Path | None = None,
    ):
        self.session = ScreenSession(frame_dir)
        self.frame_dir = frame_dir
        self.stop_event = stop_event or threading.Event()
        self.progress = progress or (lambda message: None)
        self.member_tables: list[ParsedTable] = []
        self.battle_tables: list[ParsedTable] = []
        # 同屏重复帧（滚到底后连拍）内容完全一致，PNG 字节也一样：
        # 拿文件哈希当键复用上一次的 OCR 结果，比重新推理快两个数量级。
        self.cache_dir = cache_dir if cache_dir is not None else frame_dir.parent / "ocr_cache"
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.cache_dir = None
        self.cache_hits = 0

    def _check_stop(self) -> None:
        if self.stop_event.is_set():
            raise ScannerError("用户停止了抓取。")
        # 0x8001 同时覆盖“当前按住”和“上次查询后按下过”，避免快速点按被漏掉。
        if ctypes.windll.user32.GetAsyncKeyState(F8) & 0x8001:
            self.stop_event.set()
            raise ScannerError("检测到 F8，已停止抓取。")

    def _sleep(self, seconds: float) -> None:
        """可被停止信号打断的等待，避免长时间 sleep 期间无法响应 F8。"""
        deadline = time.monotonic() + seconds
        while True:
            self._check_stop()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.05, remaining))

    def _parse_member(self, frame: CapturedFrame) -> ParsedTable:
        table = parse_member_screenshot(frame.source, cache_dir=self.cache_dir)
        if not table.rows:
            raise ScannerError(
                "没有识别到成员表格。请确认游戏停留在“成员管理 → 成员信息”页面，"
                "并确保列表没有完全被弹窗遮住。"
            )
        return table

    def _parse_battle(self, frame: CapturedFrame) -> ParsedTable:
        table = parse_battle_screenshot(frame.source, cache_dir=self.cache_dir)
        return table

    def _parse_member_page(self, frame: CapturedFrame) -> ParsedTable | None:
        """解析成员页；页面被点走或表头丢失时返回 None，由调用方决定是否恢复。"""
        try:
            table = self._parse_member(frame)
        except ScannerError:
            return None
        if table.mode != "member" or not table.rows:
            return None
        return table

    def _page_hint(self, frame: CapturedFrame) -> str:
        """OCR 粗看一下当前是哪个界面，只用于把报错说清楚。"""
        try:
            rough = parse_member_screenshot(frame.source, cache_dir=self.cache_dir)
        except Exception:
            return ""
        texts = " ".join(str(token.get("text", "")) for token in rough.raw_text)
        for label in ("俱乐部数据详情", "我的俱乐部", "成员管理"):
            if label in texts:
                return label
        return ""

    def require_member_page(self, frame: CapturedFrame) -> None:
        """确认停在“成员管理 → 成员信息”，不对就提示用户自己切页面。

        俱乐部界面层级很深（主页 / 成员管理 / 数据详情 / 战报浮层），
        自动点按钮很容易点错把页面点走，所以这里只做识别和提示。
        """
        if self._parse_member_page(frame) is not None:
            return
        where = self._page_hint(frame)
        detail = f"当前画面像是“{where}”。" if where else "当前画面不是成员列表。"
        raise ScannerError(
            f"{detail}\n\n"
            "请手动切到：我的俱乐部 → 成员管理 → 成员信息，\n"
            "确认能看到成员表格、“仅显示在线成员”没有勾选，再重新开始抓取。\n\n"
            "工具不会替你去点导航按钮，避免点错把界面点走。"
        )

    def _table_center(self, image_width: int, image_height: int) -> tuple[int, int]:
        # 表格区域通常位于窗口中央偏右；滚轮放在这里，避免落在左侧导航。
        return int(image_width * 0.55), int(image_height * 0.58)

    def _reset_to_top(self, frame: CapturedFrame) -> None:
        x, y = self._table_center(frame.image.width, frame.image.height)
        # 一格滚轮约 16 行，8 次共 40 格，足够从任何位置回到顶部。
        for _ in range(8):
            self._check_stop()
            self.session.wheel(x, y, 5)

    # 实测：拖动 153px 榜单滚动约 180px（1 行 90px），即滚动量约为拖动量的 1.18 倍。
    SCROLL_GAIN = 1.18
    # 一屏可见行数：成员页约 11 行、战报榜 7 行。翻 6 行 / 4 行时仍保留足够重叠。
    MEMBER_ROWS_PER_DRAG = 6
    BATTLE_ROWS_PER_DRAG = 4
    # OCR 没给出坐标时的兜底行高（占窗口高度比例）：成员 71px、榜单 90px @ 1389H。
    MEMBER_PITCH_FALLBACK = 0.051
    BATTLE_PITCH_FALLBACK = 0.065

    @staticmethod
    def _row_pitch(table: ParsedTable | None, height: float, fallback: float) -> float:
        """用同一帧里相邻两行的纵向间距估行高，分辨率变了也不用改代码。"""
        if table is not None:
            ys = sorted(
                float(row["y"])
                for row in table.rows
                if isinstance(row.get("y"), (int, float))
            )
            gaps = [b - a for a, b in zip(ys, ys[1:]) if 20 < b - a < 250]
            if gaps:
                return median(gaps)
        return height * fallback

    def _drag_step(
        self, frame: CapturedFrame, table: ParsedTable | None, rows: int, fallback: float
    ) -> float:
        width, height = frame.image.size
        pitch = self._row_pitch(table, height, fallback)
        distance = pitch * rows / self.SCROLL_GAIN
        return min(height * 0.42, max(height * 0.09, distance))

    def _scroll_list_down(
        self, frame: CapturedFrame, table: ParsedTable | None = None
    ) -> None:
        """成员页一次翻 6 行（一屏约 11 行），比原来一次 3 行少一半截图次数。

        起点放在列表中部（0.66H），避开页面底部的“俱乐部群邮/团队动态/辞去职务”
        按钮条和左下角“主页”入口。
        """
        width, height = frame.image.size
        x = width * 0.55
        start = height * 0.66
        distance = self._drag_step(frame, table, self.MEMBER_ROWS_PER_DRAG, self.MEMBER_PITCH_FALLBACK)
        self.session.drag(x, start, x, start - distance)

    def _scroll_battle_down(
        self, frame: CapturedFrame, table: ParsedTable | None = None
    ) -> None:
        """战报榜一屏 7 行，一次翻 4 行，相邻两帧仍重叠 3 行。"""
        width, height = frame.image.size
        x = width * 0.55
        start = height * 0.74
        distance = self._drag_step(frame, table, self.BATTLE_ROWS_PER_DRAG, self.BATTLE_PITCH_FALLBACK)
        self.session.drag(x, start, x, start - distance)

    def _wait_settled(
        self, frame: CapturedFrame, panel_y: float | None, timeout: float = 1.2
    ) -> bool:
        """拖动后轮询滚动条滑块，等它不再移动再截图。

        比“固定睡 0.45 秒”快（稳定时约 0.2 秒），也比固定等待可靠：
        滑块停住就说明列表真的停住了。读不到滑块时退回固定等待。
        """
        grab = getattr(self.session, "grab_strip", None)
        if grab is None:
            self._sleep(0.45)
            return True
        width, height = frame.image.size
        left, right, top, limit = _scrollbar_ratios(width, height, panel_y)
        last = None
        stable = 0
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._check_stop()
            strip = grab(left, top, right, limit)
            if strip is None:
                break
            thumb = _thumb_from_region(strip, 0.0)
            if thumb is None:
                break
            if last is not None and abs(thumb[1] - last) <= 1.5:
                stable += 1
                if stable >= 2:
                    return True
            else:
                stable = 0
            last = thumb[1]
            self._sleep(0.06)
        self._sleep(0.25)
        return False

    def _parse_member_after_reset(self, frame: CapturedFrame) -> ParsedTable:
        last_error: ScannerError | None = None
        for attempt in range(3):
            try:
                table = self._parse_member(frame)
            except ScannerError as exc:
                last_error = exc
                if attempt == 2:
                    raise
                self._sleep(0.6)
                self._reset_to_top(frame)
                self._sleep(0.4)
                frame = self.session.capture()
                continue
            if table.rows:
                return table
            last_error = ScannerError("没有识别到成员表格。")
            self._sleep(0.6)
            frame = self.session.capture()
        raise last_error or ScannerError("没有识别到成员表格。")

    @staticmethod
    def _counts_valid(
        online: int | None, declared: int | None, capacity: int | None
    ) -> bool:
        """页脚三个数字必须符合 0 <= 在线 <= 成员数 <= 容量。"""
        if not declared or declared <= 0:
            return False
        if capacity and (declared > capacity or capacity <= 0):
            return False
        if online is not None and declared < online:
            return False
        return True

    @staticmethod
    def _stable_declared(
        votes: list[int], online: int | None, capacity: int | None
    ) -> int | None:
        """连续 3 帧读到同一个合法总人数，才认为这个数字可信。"""
        if len(votes) < 3:
            return None
        recent = votes[-3:]
        if len(set(recent)) != 1:
            return None
        candidate = recent[0]
        return (
            candidate
            if LiveScanner._counts_valid(online, candidate, capacity)
            else None
        )

    def scan_members(self, max_frames: int = 60) -> MemberScan:
        self.progress("正在识别成员页，请不要操作鼠标键盘…")
        self.session.activate()
        # 上一次抓取结束时列表通常停在底部，必须先回顶再解析，否则表头已经滚出屏幕。
        first = self.session.capture()
        self.require_member_page(first)
        self._reset_to_top(first)
        self._sleep(0.4)
        first = self.session.capture()
        table = self._parse_member_after_reset(first)

        members_by_key: dict[str, Member] = {}
        tables: list[ParsedTable] = []
        warnings: list[str] = []
        # 每帧只投一票，首帧不再重复计入；单帧误读不能决定总人数。
        declared_votes: list[int] = []
        declared_total = table.declared_total
        online_count = table.online_count
        capacity = table.capacity
        inferred_keys: set[str] = set()
        last_count = 0
        stagnant = 0
        parse_failures = 0
        complete = False
        frames_used = 0
        last_signature: tuple = ()
        repeat_frames = 0

        for frame_number in range(max_frames):
            frames_used = frame_number + 1
            self._check_stop()
            frame = first if frame_number == 0 else self.session.capture()
            if frame_number == 0:
                current = table
            else:
                current = self._parse_member_page(frame)
                if current is None:
                    # 读不到表格可能是页面被切走、弹窗遮挡或单帧糊图。
                    # 不点按钮、也不盲拖：先原地重拍一张，连续两屏都不行就停下。
                    parse_failures += 1
                    warnings.append(f"第 {frame_number + 1} 屏没有识别到成员表格，原地重拍。")
                    if parse_failures >= 2:
                        where = self._page_hint(frame)
                        detail = f"当前画面像是“{where}”。" if where else ""
                        raise ScannerError(
                            "连续 2 屏读不到成员表格，抓取已停止。\n\n"
                            f"{detail}"
                            "请手动切回：我的俱乐部 → 成员管理 → 成员信息，\n"
                            "确认列表可见后重新开始抓取。\n\n"
                            "已识别的部分没有写入名单文件，上一次的完整名单仍然保留。"
                        )
                    self._sleep(0.8)
                    continue
                parse_failures = 0
            tables.append(current)
            self.member_tables.append(current)
            if current.declared_total:
                declared_votes.append(current.declared_total)
            online_count = current.online_count or online_count
            capacity = current.capacity or capacity
            # 滚到列表尽头后会连着截到几张一模一样的图。重复不计票，
            # 否则一次误读会被重复帧放大成“多数”，把正确的名字投下去。
            signature = tuple(
                sorted(
                    (row.get("seq"), match_key(row.get("name", "")))
                    for row in current.rows
                    if row.get("name")
                )
            )
            duplicate = bool(signature) and signature == last_signature
            if duplicate:
                repeat_frames += 1
            else:
                last_signature = signature
                for row in current.rows:
                    member = _member_from_row(row, frame.source.name)
                    key = match_key(member.name)
                    if not key:
                        continue
                    if row.get("seq_inferred"):
                        inferred_keys.add(key)
                    else:
                        inferred_keys.discard(key)
                    target = members_by_key.get(key)
                    if target is None:
                        target = members_by_key[key] = member
                    else:
                        _merge_member(target, member)
                    _record_field_votes(target, member)
                    _resolve_field_votes(target)
                    _record_seq_vote(target, row, member)
            count = len(members_by_key)
            if declared_votes:
                declared_total = Counter(declared_votes).most_common(1)[0][0]
            self.progress(
                f"成员抓取中：已识别 {count}"
                + (f"/{declared_total}" if declared_total else "")
            )
            # 页脚人数只用于最终校验，不据此提前结束：
            # 一旦这个数字被连续误读成较小值，提前结束就会漏掉后半批成员。
            # 唯一可靠的结束信号是“连续多次滚动没有新增行”，所以一定滚到列表尽头。
            candidate = self._stable_declared(declared_votes, online_count, capacity)
            if candidate:
                declared_total = candidate
            if count == last_count:
                stagnant += 1
            else:
                stagnant = 0
            last_count = count
            if stagnant >= 3:
                warnings.append("连续滚动 3 次没有发现新成员，已停止。")
                break
            self._scroll_list_down(frame, current)
            # 等滚动条滑块停稳再截下一张，避免截到动画中途的糊帧。
            self._wait_settled(frame, None, timeout=1.0)

        if declared_votes:
            valid_votes = [
                value
                for value in declared_votes
                if self._counts_valid(online_count, value, capacity)
            ]
            counts = Counter(valid_votes or declared_votes)
            declared_total = counts.most_common(1)[0][0]
            if len(counts) > 1:
                warnings.append(
                    "成员总人数 OCR 前后不一致："
                    + "、".join(f"{value}×{count}" for value, count in counts.items())
                    + f"；采用出现最多的 {declared_total}。"
                )
        if not complete and max_frames > 0 and frames_used >= max_frames:
            warnings.append(f"达到最大截图数 {max_frames}，名单可能没有抓全。")
        if inferred_keys:
            warnings.append(
                f"有 {len(inferred_keys)} 位成员的序号未识别，已按顺序补号，请核对列表顺序。"
            )

        # 每个名字在多次截图中会读到不同的序号（例如 80 被读成 8），取出现最多的那个。
        for member in members_by_key.values():
            votes = member.raw.get("seq_votes") or {}
            if votes:
                member.seq = max(
                    votes.items(), key=lambda item: (item[1][0], item[1][1])
                )[0]

        by_seq: dict[int, Member] = {}
        leftovers: list[Member] = []
        seq_conflicts: set[int] = set()
        for member in members_by_key.values():
            seq = member.seq
            if seq is None:
                leftovers.append(member)
                continue
            if declared_total and seq > declared_total:
                member.seq = None
                leftovers.append(member)
                continue
            current = by_seq.get(seq)
            if current is None:
                by_seq[seq] = member
                continue
            seq_conflicts.add(seq)
            if _seq_strength(member, seq) > _seq_strength(current, seq):
                keep, drop = member, current
            else:
                keep, drop = current, member
            # 同一序号读到两个名字时，保留票数高的，但把两个名字都留给人工核对。
            keep.raw.setdefault("name_alt", drop.name)
            by_seq[seq] = keep
            drop.seq = None
            leftovers.append(drop)

        expected = set(range(1, declared_total + 1)) if declared_total else set()
        covered = bool(expected) and expected == set(by_seq)
        if covered:
            if leftovers:
                warnings.append(
                    f"已忽略 {len(leftovers)} 条重复/低置信度识别："
                    + "、".join(member.name for member in leftovers[:10])
                )
            merged_members = list(by_seq.values())
        else:
            merged_members = list(by_seq.values()) + leftovers
        if seq_conflicts:
            warnings.append(
                "以下序号在不同截图里读到不同姓名，已按出现次数保留："
                + "、".join(str(item) for item in sorted(seq_conflicts))
            )

        members = sorted(
            merged_members,
            key=lambda member: (member.seq is None, member.seq or 999999, member.name),
        )
        expected = set(range(1, declared_total + 1)) if declared_total else set()
        actual = {member.seq for member in members if member.seq is not None}
        if expected and not expected.issubset(actual):
            missing = sorted(expected - actual)
            warnings.append(
                f"成员序号缺少 {len(missing)} 个："
                + ", ".join(str(item) for item in missing[:30])
            )
        if not declared_total:
            warnings.append("未识别到“成员：在线/总人数/容量”页脚，无法校验全名单。")
        return MemberScan(
            members=members,
            tables=tables,
            online_count=online_count,
            declared_total=declared_total,
            capacity=capacity,
            complete=bool(
                declared_total
                and actual
                and max(actual) == declared_total
                and expected.issubset(actual)
                and len(members) >= declared_total
                and self._counts_valid(online_count, declared_total, capacity)
            ),
            warnings=warnings,
        )

    def _find_token(
        self,
        table: ParsedTable,
        texts: tuple[str, ...],
        *,
        image_width: float,
        image_height: float,
        max_x_ratio: float = 0.30,
        max_y_ratio: float = 0.60,
    ) -> dict | None:
        candidates = []
        for token in table.raw_text:
            text = clean_text(token.get("text", ""))
            if not text or not any(item in text for item in texts):
                continue
            x = float(token.get("x", 0))
            width = float(token.get("width", 1))
            y = float(token.get("y", 0))
            if x <= image_width * max_x_ratio and y <= image_height * max_y_ratio:
                candidates.append((x, y, width, token))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[1], item[0]))
        return candidates[0][3]

    def _select_mode(self, mode: str) -> None:
        label = self.MODE_LABELS[mode]
        frame = self.session.capture()
        table = self._parse_battle(frame)
        if table.mode not in self.MODE_LABELS:
            raise ScannerError(
                "没有识别到“俱乐部数据详情”榜单。请先在游戏中打开该页面，"
                "确认能看到战略/输出/治疗的筛选框和排行榜表格。"
            )
        if table.mode == mode and table.rows:
            return
        current = self._find_token(
            table,
            tuple(self.MODE_LABELS.values()),
            image_width=frame.image.width,
            image_height=frame.image.height,
            max_x_ratio=0.28,
            max_y_ratio=0.45,
        )
        if current:
            self.session.click(
                float(current["x"]) + float(current["width"]) / 2,
                float(current["y"]) + float(current["height"]) / 2,
            )
        else:
            self.session.click(frame.image.width * 0.075, frame.image.height * 0.155)
        self._sleep(0.45)
        menu_frame = self.session.capture()
        menu_table = self._parse_battle(menu_frame)
        target = self._find_token(
            menu_table,
            (label,),
            image_width=menu_frame.image.width,
            image_height=menu_frame.image.height,
            max_x_ratio=0.30,
            max_y_ratio=0.60,
        )
        if target:
            self.session.click(
                float(target["x"]) + float(target["width"]) / 2,
                float(target["y"]) + float(target["height"]) / 2,
            )
        else:
            # 兜底：菜单项按相对行高定位；只在 OCR 未识别到菜单文字时使用。
            y = menu_frame.image.height * self.MODE_FALLBACK_Y[mode]
            self.session.click(menu_frame.image.width * 0.075, y)
        self._sleep(0.75)
        after_table = self._parse_battle(self.session.capture())
        for _ in range(2):
            if after_table.mode == mode:
                break
            self._sleep(0.6)
            after_table = self._parse_battle(self.session.capture())
        if after_table.mode != mode:
            raise ScannerError(
                f"无法切换到“{label}”，当前识别为“{after_table.mode}”。"
                "请确认下拉菜单已关闭，并保持数据详情页在最前面。"
            )

    def _has_bottom_marker(
        self,
        table: ParsedTable,
        image_width: int | None = None,
        image_height: int | None = None,
    ) -> bool:
        tokens = table.raw_text
        if not tokens:
            return False
        width = float(image_width or max(
            float(item.get("x", 0)) + float(item.get("width", 0)) for item in tokens
        ) or 1)
        height = float(image_height or max(
            float(item.get("y", 0)) + float(item.get("height", 0)) for item in tokens
        ) or 1)
        # 已解析出的玩家姓名不能被当成“到底”提示（例如角色名里带“到底”）。
        row_names = [
            match_key(row.get("name", ""))
            for row in table.rows[-4:]
            if row.get("name")
        ]
        for item in tokens:
            text = clean_text(item.get("text", ""))
            if not text or len(text) > 12:
                continue
            y = float(item.get("y", 0))
            token_height = float(item.get("height", 0))
            if y + token_height < height * 0.82:
                continue
            center_x = float(item.get("x", 0)) + float(item.get("width", 0)) / 2
            if not (width * 0.22 <= center_x <= width * 0.78):
                continue
            key = match_key(text)
            if not key:
                continue
            if any(name and (name in key or key in name) for name in row_names):
                continue
            if any(phrase in text for phrase in BOTTOM_PHRASES):
                return True
            if text in {"见底", "已到底"}:
                return True
        return False

    def _has_no_data_marker(self, table: ParsedTable) -> bool:
        words = ("暂无数据", "没有数据", "暂无记录", "无记录", "暂无排名")
        text = " ".join(str(item.get("text", "")) for item in table.raw_text)
        return any(word in text for word in words)

    def _scan_one_mode(
        self, mode: str, max_frames: int = 90
    ) -> tuple[list[WarRow], list[ParsedTable], bool, list[str]]:
        label = self.MODE_LABELS[mode]
        self.progress(f"正在抓取“{label}”…")
        self._select_mode(mode)
        frame = self.session.capture()
        self._reset_to_top(frame)
        self._sleep(0.45)
        frame = self.session.capture()
        table = self._parse_battle(frame)
        if table.mode != mode:
            raise ScannerError(f"“{label}”页面模式识别异常：{table.mode}")
        if not table.rows and self._has_no_data_marker(table):
            # 空榜直接决定“全员未参战”，必须再等一帧确认，避免切榜瞬间的加载提示误判。
            self._sleep(0.8)
            confirm = self._parse_battle(self.session.capture())
            if (
                confirm.mode == mode
                and not confirm.rows
                and self._has_no_data_marker(confirm)
            ):
                warnings = [f"{label}榜单显示无数据，按空榜处理。"]
                return [], [table, confirm], True, warnings
            table = confirm

        tables: list[ParsedTable] = [table]
        bottom = False
        bottom_hits = 0
        reached_stop = False
        no_growth = 0
        best_rank = 0
        bar_ratio: float | None = None
        pending: CapturedFrame | None = frame
        for frame_number in range(max_frames):
            self._check_stop()
            if frame_number == 0 and pending is not None:
                # 回顶后那一帧已经解析过，别浪费一次截图 + OCR。
                current, parsed = pending, table
                pending = None
            else:
                current = self.session.capture()
                parsed = self._parse_battle(current)
                tables.append(parsed)
                self.battle_tables.append(parsed)
            panel_y = _fixed_panel_y(tables[-14:])
            pairs = _frame_pairs(parsed, panel_y)
            top = pairs[-1][0] if pairs else 0
            self.progress(f"{label}抓取中：已翻到第 {max(top, best_rank)} 名")
            bar_ratio = _scrollbar_ratio(current.image, panel_y)
            # 连续两帧都识别到页脚提示才算到底，避免单帧误触发。
            if self._has_bottom_marker(parsed, current.image.width, current.image.height):
                bottom_hits += 1
            else:
                bottom_hits = 0
            if bottom_hits >= 2:
                bottom = True
                reached_stop = True
                break
            if top > best_rank:
                best_rank = top
                no_growth = 0
            else:
                no_growth += 1
            # 滑块已经停在下半段，又连着几屏翻不出新名次，才算真的到底。
            if no_growth >= 2 and bar_ratio is not None and bar_ratio >= 0.9:
                bottom = True
                reached_stop = True
                break
            if no_growth >= 5:
                reached_stop = True
                break
            self._scroll_battle_down(current, parsed)
            self._wait_settled(current, panel_y)
        if reached_stop and not bottom and bar_ratio is not None and bar_ratio < 0.3:
            # 滑块还在顶部却再也翻不动，说明拖动没生效（权限/坐标问题），必须提示。
            self.progress(f"{label}：滚动没有生效，可能未以管理员权限运行。")
        return self._finalize_mode(mode, tables, bottom, reached_stop)

    def _finalize_mode(
        self,
        mode: str,
        tables: list[ParsedTable],
        bottom: bool,
        reached_stop: bool,
    ) -> tuple[list[WarRow], list[ParsedTable], bool, list[str]]:
        """按“排名→姓名”投票定榜。

        滚动过程中的过渡帧会把排名读错（例如把 21 读成 8），或者把页面底部固定的
        “本人排名”栏并进最后一行。单帧可能出错，但同一个排名在几十帧里绝大多数
        是一致的，所以只保留票数最高的姓名，并且绝不按顺序补号。
        """
        label = self.MODE_LABELS[mode]
        warnings: list[str] = []
        panel_y = _fixed_panel_y(tables)
        votes: dict[int, dict[str, dict]] = {}
        stale_frames = 0
        gaps: list[tuple[int, int]] = []
        accepted_max = 0
        frames_with_rows = 0
        last_signature: tuple = ()
        repeat_frames = 0
        for table in tables:
            if table.mode != mode:
                continue
            pairs = _frame_pairs(table, panel_y)
            if not pairs:
                continue
            signature = tuple((rank, match_key(row.get("name", ""))) for rank, row in pairs)
            if signature == last_signature:
                # 拖到底之后会连着截到几张一样的图，重复不计票，避免放大小概率误读。
                repeat_frames += 1
                continue
            last_signature = signature
            frames_with_rows += 1
            top = pairs[-1][0]
            if accepted_max and top < accepted_max - 2:
                # 往回跳的帧是滚动动画的残帧，整帧丢弃。
                stale_frames += 1
                continue
            low = pairs[0][0]
            if accepted_max and low > accepted_max + 1:
                gaps.append((accepted_max + 1, low - 1))
            accepted_max = max(accepted_max, top)
            for rank, row in pairs:
                war = _war_from_row(row, mode, str(row.get("source") or ""))
                if not match_key(war.name):
                    continue
                slot = votes.setdefault(rank, {})
                key = match_key(war.name)
                entry = slot.get(key)
                if entry is None:
                    slot[key] = {"war": war, "count": 1, "confidence": war.confidence or 0.0}
                else:
                    entry["count"] += 1
                    _merge_war(entry["war"], war)
                    confidence = war.confidence or 0.0
                    if confidence > entry["confidence"]:
                        entry["confidence"] = confidence
                        entry["war"].name = war.name
                        entry["war"].confidence = war.confidence

        values: list[WarRow] = []
        tied_ranks: list[int] = []
        alt_names: dict[int, str] = {}
        for rank in sorted(votes):
            slot = votes[rank]
            ordered = sorted(
                slot.values(), key=lambda item: (item["count"], item["confidence"]), reverse=True
            )
            best = ordered[0]
            if len(ordered) > 1:
                runner_up = ordered[1]
                # 只有输家也拿到 2 票以上才值得提示，单帧残影不打扰使用者。
                if runner_up["count"] >= 2 or best["count"] <= 2:
                    alt_names[rank] = runner_up["war"].name
                if runner_up["count"] >= best["count"] and runner_up["confidence"] >= best["confidence"]:
                    tied_ranks.append(rank)
            war = best["war"]
            war.raw = dict(war.raw or {})
            war.raw["votes"] = best["count"]
            values.append(war)

        actual_ranks = set(votes)
        max_rank = max(actual_ranks) if actual_ranks else 0
        missing = sorted(set(range(1, max_rank + 1)) - actual_ranks)
        if alt_names:
            warnings.append(
                f"{label}有 {len(alt_names)} 个排名在不同截图里读到不同姓名，已按出现次数保留："
                + "、".join(
                    f"{rank}→{alt_names[rank]}"
                    for rank in sorted(alt_names)[:12]
                )
            )
        if tied_ranks:
            warnings.append(
                f"{label}以下排名两种读法票数相同，无法判定，已标记为待核对："
                + "、".join(str(item) for item in sorted(tied_ranks)[:30])
            )
        if missing:
            warnings.append(
                f"{label}排名缺少 {len(missing)} 个："
                + ", ".join(str(item) for item in missing[:30])
            )
        if gaps:
            warnings.append(
                f"{label}有 {len(gaps)} 处滚动跳过了排名（"
                + "、".join(f"{low}-{high}" for low, high in gaps[:10])
                + "），建议放慢滚动重抓。"
            )
        if stale_frames or repeat_frames:
            detail = []
            if stale_frames:
                detail.append(f"{stale_frames} 帧往回跳的残图")
            if repeat_frames:
                detail.append(f"{repeat_frames} 帧重复画面")
            warnings.append(f"{label}已忽略 " + "、".join(detail) + "。")
        complete = bool(values) and not missing and not tied_ranks and bottom
        if not bottom:
            warnings.append(f"{label}滚动条没有停到底部，列表末尾可能没抓全，需人工确认。")
        if not reached_stop:
            warnings.append(f"{label}达到最大截图数仍未确认到底，已标记为不完整。")
        if not frames_with_rows:
            warnings.append(f"{label}没有任何一帧读到榜单行。")
        return values, tables, complete, warnings

    def scan_battle(self, max_frames: int = 120) -> BattleScan:
        rows: dict[str, WarRow] = {}
        tables: list[ParsedTable] = []
        mode_counts: dict[str, int] = {}
        mode_complete: dict[str, bool] = {}
        mode_failed: dict[str, bool] = {}
        warnings: list[str] = []
        all_complete = True
        for mode in self.MODE_ORDER:
            try:
                values, mode_tables, complete, mode_warnings = self._scan_one_mode(
                    mode, max_frames=max_frames
                )
            except ScannerError as exc:
                if self.stop_event.is_set() or "F8" in str(exc) or "停止" in str(exc):
                    raise
                warnings.append(f"{self.MODE_LABELS[mode]}抓取失败：{exc}")
                mode_failed[mode] = True
                mode_complete[mode] = False
                all_complete = False
                continue
            mode_counts[mode] = len(values)
            mode_complete[mode] = complete
            tables.extend(mode_tables)
            warnings.extend(mode_warnings)
            all_complete = all_complete and complete
            for row in values:
                key = match_key(row.name)
                if not key:
                    continue
                if key in rows:
                    _merge_war(rows[key], row)
                else:
                    rows[key] = row
        values = sorted(
            rows.values(),
            key=lambda row: (
                row.rank_strategy or row.rank_output or row.rank_heal or 999999,
                row.name,
            ),
        )
        if not values:
            detail = warnings[0] if warnings else "没有识别到任何榜单行。"
            raise ScannerError(
                "三组榜单都没有抓到数据。请确认游戏停留在“俱乐部数据详情”页面。"
                f"\n\n{detail}"
            )
        return BattleScan(
            war_rows=values,
            tables=tables,
            mode_counts=mode_counts,
            complete=all_complete,
            mode_complete=mode_complete,
            mode_failed=mode_failed,
            warnings=warnings,
        )


WAR_EXPORT_FIELDS = (
    "name",
    "school",
    "club",
    "kill",
    "assist",
    "contribution",
    "damage",
    "armor_break",
    "building_damage",
    "core_damage",
    "tower_break",
    "heal",
    "serious_injury",
    "tank",
    "revive",
    "resource",
    "fire_bone",
    "rank_strategy",
    "rank_output",
    "rank_heal",
    "source",
    "confidence",
)


def battle_payload(scan: BattleScan) -> dict:
    """把战报扫描结果转成 work/live_battle.json 的结构。"""
    return {
        "complete": scan.complete,
        "mode_counts": scan.mode_counts,
        "mode_complete": scan.mode_complete,
        "mode_failed": scan.mode_failed,
        "warnings": scan.warnings,
        "war_rows": [
            {field: getattr(row, field) for field in WAR_EXPORT_FIELDS}
            for row in scan.war_rows
        ],
    }


def member_payload(scan: MemberScan) -> dict:
    """把成员扫描结果转成 work/live_members.json 的结构。"""
    return {
        "online_count": scan.online_count,
        "declared_total": scan.declared_total,
        "capacity": scan.capacity,
        "complete": scan.complete,
        "assumed_complete": scan.assumed_complete,
        "warnings": scan.warnings,
        "members": [
            {
                "seq": member.seq,
                "name": member.name,
                "server": member.server,
                "role": member.role,
                "certified": member.certified,
                "level": member.level,
                "school": member.school,
                "power": member.power,
                "joined": member.joined_raw,
                "joined_days": member.joined_days,
                "online": member.last_online,
                "source": member.source,
                "confidence": member.confidence,
                "name_alt": (member.raw or {}).get("name_alt"),
            }
            for member in scan.members
        ],
    }


def _member_from_row(row: dict, source: str) -> Member:
    return Member(
        name=display_name(row.get("name", "")),
        seq=parse_int(row.get("seq")),
        server=display_name(row.get("server", "")),
        role=display_name(row.get("role", "")),
        certified=display_name(row.get("certified", "")),
        level=parse_int(row.get("level")),
        school=normalize_school(row.get("school", "")),
        power=parse_int(row.get("power")),
        joined_raw=display_name(row.get("joined", "")),
        joined_days=parse_days_ago(row.get("joined", "")),
        last_online=display_name(row.get("online", "")),
        source=source,
        confidence=row.get("confidence"),
        raw=row,
    )


def _merge_member(target: Member, source: Member) -> None:
    for field in (
        "seq",
        "server",
        "role",
        "certified",
        "level",
        "school",
        "power",
        "joined_raw",
        "joined_days",
        "last_online",
    ):
        if is_missing(getattr(target, field)) and not is_missing(getattr(source, field)):
            setattr(target, field, getattr(source, field))


# 一屏看到 10~11 人、每次滚 6 人，所以同一行通常会被相邻两帧各拍一次。
# 这些字段按“多帧票数”取值，比先到先得更稳；单帧误读会被另一帧顶掉。
_MEMBER_VOTE_FIELDS = (
    "server",
    "role",
    "certified",
    "level",
    "school",
    "power",
    "joined_raw",
    "joined_days",
    "last_online",
)

# 只有这两列会进到报表结论里，票数打平时要提醒人工核对。
_MEMBER_CONFLICT_FIELDS = ("school", "power")


def _record_field_votes(target: Member, source: Member) -> None:
    """给每个字段投一票，置信度只用来打破平票。"""
    votes = target.raw.setdefault("field_votes", {})
    for field in _MEMBER_VOTE_FIELDS:
        value = getattr(source, field)
        if is_missing(value):
            continue
        bucket = votes.setdefault(field, {})
        entry = bucket.get(value) or [0, 0.0]
        bucket[value] = [entry[0] + 1, max(entry[1], source.confidence or 0.0)]


def _resolve_field_votes(target: Member) -> None:
    """取票数最多的读数；票数相同时保留先读到的值，并把冲突记下来。"""
    votes = target.raw.get("field_votes") or {}
    conflicts: list[str] = []
    for field, bucket in votes.items():
        if not bucket:
            continue
        ranked = sorted(
            bucket.items(), key=lambda item: (item[1][0], item[1][1]), reverse=True
        )
        setattr(target, field, ranked[0][0])
        tied = len(ranked) > 1 and ranked[1][1][0] == ranked[0][1][0]
        if tied and field in _MEMBER_CONFLICT_FIELDS:
            conflicts.append(field)
    if conflicts:
        target.raw["field_conflicts"] = conflicts
    else:
        target.raw.pop("field_conflicts", None)


def _record_seq_vote(target: Member, row: dict, member: Member) -> None:
    """记录“这个名字在第 N 号”的投票，用于纠正个别截图里的序号误读。"""
    if row.get("seq_inferred"):
        return
    seq = parse_int(row.get("seq"))
    if not seq or seq <= 0:
        return
    votes = target.raw.setdefault("seq_votes", {})
    entry = votes.get(seq) or [0, 0.0]
    votes[seq] = [entry[0] + 1, max(entry[1], member.confidence or 0.0)]


def _seq_strength(member: Member, seq: int) -> tuple[int, float]:
    votes = (member.raw.get("seq_votes") or {}).get(seq) or [0, 0.0]
    return (votes[0], votes[1])


def _war_from_row(row: dict, mode: str, source: str) -> WarRow:
    war = WarRow(
        name=display_name(row.get("name", "")),
        school=normalize_school(row.get("school", "")),
        club=display_name(row.get("club", "")),
        source=source,
        confidence=row.get("confidence"),
        raw={"mode": mode, "cells": row},
    )
    if mode == "strategy":
        war.rank_strategy = parse_int(row.get("rank"))
        war.kill = parse_int(row.get("kill"))
        war.assist = parse_int(row.get("assist"))
        war.contribution = parse_int(row.get("contribution"))
    elif mode == "output":
        war.rank_output = parse_int(row.get("rank"))
        war.damage = parse_int(row.get("damage"))
        war.building_damage = parse_int(row.get("building_damage"))
        war.core_damage = parse_int(row.get("core_damage"))
    elif mode == "healing":
        war.rank_heal = parse_int(row.get("rank"))
        war.heal = parse_int(row.get("heal"))
        war.serious_injury = parse_int(row.get("serious_injury"))
        war.tank = parse_int(row.get("tank"))
    return war


def _merge_war(target: WarRow, source: WarRow) -> None:
    for field in (
        "school",
        "club",
        "kill",
        "assist",
        "contribution",
        "damage",
        "building_damage",
        "core_damage",
        "heal",
        "serious_injury",
        "tank",
        "rank_strategy",
        "rank_output",
        "rank_heal",
    ):
        if is_missing(getattr(target, field)) and not is_missing(getattr(source, field)):
            setattr(target, field, getattr(source, field))
