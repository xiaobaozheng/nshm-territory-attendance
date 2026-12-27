from __future__ import annotations

import os
import shutil
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDate, QObject, Qt, QThread, Signal, Slot
from PySide6.QtGui import QColor, QFont, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QDateEdit,
)

from .live_pipeline import LiveBuildResult, run_live_build
from .normalize import display_name, match_key, normalize_school, parse_int
from .taskbar import TaskbarProgress
from .screen_scanner import (
    MODE_LABELS,
    BattleScan,
    LiveScanner,
    MemberScan,
    ScannerError,
    _force_foreground,
    battle_override_blockers,
    find_game_window,
    set_dpi_awareness,
)


if getattr(sys, "frozen", False):
    # PyInstaller 打包后模块在临时目录里，用户数据（outputs/logs/data）要放在 exe 旁边。
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parents[1]

STYLE = """
QWidget {
    background: #f4ecdf;
    color: #33231a;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei";
    font-size: 13px;
}
QFrame#Sidebar {
    background: #2c1a11;
    border: none;
}
QLabel#Brand {
    color: #f2dfb9;
    background: transparent;
    font-size: 21px;
    font-weight: 700;
}
QLabel#BrandSub {
    color: #b8976a;
    background: transparent;
    font-size: 11px;
}
QLabel#BrandTip {
    color: #a98d70;
    background: transparent;
    font-size: 11px;
}
QLabel#StepActive {
    color: #2b1a12;
    background: #d9b477;
    border-radius: 6px;
    padding: 9px 12px;
    font-weight: 700;
}
QLabel#StepDone {
    color: #9fd0a8;
    background: transparent;
    padding: 9px 12px;
}
QLabel#StepTodo {
    color: #9b8068;
    background: transparent;
    padding: 9px 12px;
}
QLabel#PageTitle {
    font-size: 24px;
    font-weight: 700;
    color: #3b2416;
}
QLabel#PageSub {
    color: #7b5c44;
    font-size: 12px;
}
QLabel#SectionTitle {
    font-size: 15px;
    font-weight: 700;
    color: #5a3721;
}
QLabel#Hint {
    color: #6b4a33;
    background: #fff8ea;
    border: 1px solid #e4cfab;
    border-radius: 8px;
    padding: 12px;
}
QLabel#Warn {
    color: #7a3a13;
    background: #ffedcf;
    border: 1px solid #e8b06c;
    border-radius: 8px;
    padding: 12px;
}
QLabel#MetricLabel {
    color: #7b5c44;
    font-size: 11px;
}
QLabel#MetricValue {
    color: #3b2416;
    font-size: 24px;
    font-weight: 700;
}
QFrame#Card {
    background: #fffaf0;
    border: 1px solid #e2ceb0;
    border-radius: 10px;
}
QLineEdit, QDateEdit, QComboBox {
    background: #fffdf8;
    border: 1px solid #d9c3a2;
    border-radius: 6px;
    padding: 7px 9px;
    selection-background-color: #c8a15a;
}
QLineEdit:focus, QDateEdit:focus, QComboBox:focus {
    border: 1px solid #b4884a;
}
QPushButton {
    background: #fffaf0;
    border: 1px solid #cdb18c;
    border-radius: 7px;
    padding: 8px 16px;
}
QPushButton:hover {
    background: #f6ead5;
}
QPushButton:disabled {
    color: #b6a696;
    background: #efe7da;
    border-color: #ded2c0;
}
QPushButton#Primary {
    background: #9b6a2f;
    color: #fff8ea;
    border: 1px solid #855623;
    font-weight: 700;
    padding: 10px 22px;
}
QPushButton#Primary:hover {
    background: #ad7836;
}
QPushButton#Primary:disabled {
    background: #c9b49a;
    color: #f6efe4;
    border-color: #b9a184;
}
QPushButton#Danger {
    background: #8e3b2c;
    color: #fff5ef;
    border: 1px solid #74291d;
}
QPlainTextEdit {
    background: #26170f;
    color: #eadcc4;
    border: 1px solid #3e2a1d;
    border-radius: 8px;
    padding: 8px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
}
QTableWidget {
    background: #fffdf8;
    border: 1px solid #ddc9ab;
    border-radius: 8px;
    gridline-color: #eee1cc;
}
QHeaderView::section {
    background: #5a3721;
    color: #f6ead5;
    border: none;
    padding: 8px;
    font-weight: 700;
}
QProgressBar {
    border: 1px solid #d8c2a1;
    border-radius: 6px;
    background: #fffaf0;
    text-align: center;
    height: 16px;
}
QProgressBar::chunk {
    background: #b98a45;
    border-radius: 5px;
}
QScrollBar:vertical {
    background: #f3e8d6;
    width: 10px;
}
QScrollBar::handle:vertical {
    background: #c3a173;
    border-radius: 5px;
    min-height: 28px;
}
"""


class MemberWorker(QObject):
    message = Signal(str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, frame_dir: Path, stop_event: threading.Event):
        super().__init__()
        self.frame_dir = frame_dir
        self.stop_event = stop_event

    @Slot()
    def run(self) -> None:
        try:
            scanner = LiveScanner(
                frame_dir=self.frame_dir,
                stop_event=self.stop_event,
                progress=self.message.emit,
            )
            self.done.emit(scanner.scan_members())
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            # 任何异常路径都要让线程事件循环退出，否则线程会一直挂着。
            QThread.currentThread().quit()


class BattleWorker(QObject):
    message = Signal(str)
    done = Signal(object, object)
    failed = Signal(str)

    def __init__(
        self,
        frame_dir: Path,
        stop_event: threading.Event,
        *,
        club: str,
        week: str,
        report_date: str,
        output: Path,
        member_scan: MemberScan,
    ):
        super().__init__()
        self.frame_dir = frame_dir
        self.stop_event = stop_event
        self.club = club
        self.week = week
        self.report_date = report_date
        self.output = output
        self.member_scan = member_scan

    @Slot()
    def run(self) -> None:
        try:
            scanner = LiveScanner(
                frame_dir=self.frame_dir,
                stop_event=self.stop_event,
                progress=self.message.emit,
            )
            scan = scanner.scan_battle()
            self.message.emit("三组榜单抓取结束，正在生成 CSV 与 Excel……")
            result = run_live_build(
                self.member_scan,
                scan,
                output=self.output,
                club=self.club,
                week=self.week,
                report_date=self.report_date,
            )
            self.done.emit(scan, result)
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            QThread.currentThread().quit()


class Wizard(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        set_dpi_awareness()
        self.setWindowTitle("逆水寒 · 领地战考勤助手")
        self.resize(1120, 790)
        self.setMinimumSize(980, 700)
        self.member_scan: MemberScan | None = None
        self.battle_scan: BattleScan | None = None
        self.build_result: LiveBuildResult | None = None
        self.review_names: list[str | None] = []
        self.review_meta: list[tuple[str, str]] = []
        self.user_aliases: dict[str, str] = {}
        self.stop_event = threading.Event()
        self.thread: QThread | None = None
        self.worker: QObject | None = None
        self.taskbar = TaskbarProgress()
        self._base_title = "逆水寒 · 领地战考勤助手"
        self.step_labels: list[QLabel] = []
        self._cleanup_old_frames()
        self._build_ui()
        self.setStyleSheet(STYLE)
        self._set_step(0)

    def _build_ui(self) -> None:
        root = QWidget()
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_sidebar())

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_page_member())
        self.pages.addWidget(self._build_page_member_review())
        self.pages.addWidget(self._build_page_switch())
        self.pages.addWidget(self._build_page_battle())
        self.pages.addWidget(self._build_page_result())
        layout.addWidget(self.pages, 1)
        self.setCentralWidget(root)

    def _cleanup_old_frames(self) -> None:
        cutoff = time.time() - 7 * 24 * 3600
        root = APP_DIR / "work" / "scan_frames"
        if root.exists():
            for child in root.iterdir():
                try:
                    if child.is_dir() and child.stat().st_mtime < cutoff:
                        shutil.rmtree(child, ignore_errors=True)
                except OSError:
                    continue
        # OCR 缓存（同屏重复帧复用）也按 7 天清，别让它无限长。
        cache = APP_DIR / "work" / "ocr_cache"
        if cache.exists():
            for entry in cache.iterdir():
                try:
                    if entry.is_file() and entry.stat().st_mtime < cutoff:
                        entry.unlink()
                except OSError:
                    continue

    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(228)
        box = QVBoxLayout(sidebar)
        box.setContentsMargins(20, 28, 20, 22)
        box.setSpacing(6)
        brand = QLabel("领地战考勤")
        brand.setObjectName("Brand")
        box.addWidget(brand)
        sub = QLabel("成员名单 · 三榜数据 · Excel / CSV")
        sub.setObjectName("BrandSub")
        box.addWidget(sub)
        box.addSpacing(24)
        steps = [
            "1  准备与成员抓取",
            "2  核对成员名单",
            "3  切换到数据详情",
            "4  抓取战略 / 输出 / 治疗",
            "5  核对并导出",
        ]
        for index, text in enumerate(steps):
            label = QLabel(text)
            label.setWordWrap(True)
            label.setObjectName("StepTodo")
            box.addWidget(label)
            self.step_labels.append(label)
        box.addStretch(1)
        tip = QLabel(
            "抓取期间不要移动鼠标或按键。\n"
            "紧急停止：F8 或界面上的红色按钮。\n\n"
            "所有数据只在本机处理。"
        )
        tip.setObjectName("BrandTip")
        tip.setWordWrap(True)
        box.addWidget(tip)
        return sidebar

    def _page_header(self, title: str, subtitle: str) -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(6)
        heading = QLabel(title)
        heading.setObjectName("PageTitle")
        box.addWidget(heading)
        sub = QLabel(subtitle)
        sub.setObjectName("PageSub")
        sub.setWordWrap(True)
        box.addWidget(sub)
        return box

    def _card(self) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        return card, layout

    def _build_page_member(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(30, 26, 30, 24)
        outer.setSpacing(14)
        outer.addLayout(
            self._page_header(
                "第 1 步 · 抓取完整成员名单",
                "工具会识别游戏窗口、滚动成员列表并读取序号 / 成员 / 职业 / 总战力 / 加入时间 / 上次在线。",
            )
        )

        banner = QLabel(
            "开始前请确认：\n"
            "① 游戏已启动并进入俱乐部；② 打开“成员管理 → 成员信息”；③ 列表滚动条在最顶部；\n"
            "④ “仅显示在线成员”不要勾选，否则只能抓到在线成员。\n"
            "工具会用底部“成员：在线/总数/容量”校验人数，例如 32/90/90 表示应抓 90 人。"
        )
        banner.setObjectName("Hint")
        banner.setWordWrap(True)
        outer.addWidget(banner)

        form_card, form = self._card()
        form.addWidget(self._section_title("基础信息"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.addWidget(QLabel("俱乐部"), 0, 0)
        self.club_edit = QLineEdit("地狱之吻")
        grid.addWidget(self.club_edit, 0, 1)
        grid.addWidget(QLabel("周期 / 周次"), 0, 2)
        self.week_edit = QLineEdit("上期领地战")
        grid.addWidget(self.week_edit, 0, 3)
        grid.addWidget(QLabel("报表日期"), 1, 0)
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDate(QDate.currentDate())
        grid.addWidget(self.date_edit, 1, 1)
        grid.addWidget(QLabel("输出目录"), 1, 2)
        self.output_edit = QLineEdit(str(APP_DIR / "outputs"))
        grid.addWidget(self.output_edit, 1, 3)
        browse = QPushButton("选择…")
        browse.clicked.connect(self._choose_output_dir)
        grid.addWidget(browse, 1, 4)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 2)
        form.addLayout(grid)

        self.window_status = QLabel("游戏窗口：未检测")
        self.window_status.setStyleSheet("color:#7b5c44;")
        form.addWidget(self.window_status)
        outer.addWidget(form_card)

        actions = QHBoxLayout()
        self.detect_button = QPushButton("检测游戏窗口")
        self.detect_button.clicked.connect(self._detect_window)
        actions.addWidget(self.detect_button)
        actions.addStretch(1)
        self.start_member_button = QPushButton("开始抓取成员名单")
        self.start_member_button.setObjectName("Primary")
        self.start_member_button.clicked.connect(self._confirm_and_scan_members)
        actions.addWidget(self.start_member_button)
        self.member_next_button = QPushButton("查看成员核对 →")
        self.member_next_button.setEnabled(False)
        self.member_next_button.clicked.connect(self._show_member_review)
        actions.addWidget(self.member_next_button)
        outer.addLayout(actions)

        self.member_log = QPlainTextEdit()
        self.member_log.setReadOnly(True)
        self.member_log.setPlaceholderText("抓取日志会显示在这里。")
        outer.addWidget(self.member_log, 1)
        self.member_summary = QLabel("")
        self.member_summary.setWordWrap(True)
        outer.addWidget(self.member_summary)
        return page

    def _build_page_member_review(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(30, 26, 30, 24)
        outer.setSpacing(12)
        outer.addLayout(
            self._page_header(
                "第 2 步 · 核对成员名单",
                "OCR 偶尔会把生僻字或装饰符号认错。请对照游戏快速扫一眼高亮行，可直接双击修改。",
            )
        )
        hint = QLabel(
            "黄色行表示建议核对（置信度偏低、名字过短或可能被截断）。"
            "修改会直接用于后续出勤匹配；序号、加入时间、上次在线不在这里改动。"
        )
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        outer.addWidget(hint)
        self.member_review_status = QLabel("尚未抓取成员。")
        self.member_review_status.setStyleSheet("color:#6b4a33;font-weight:700;")
        outer.addWidget(self.member_review_status)
        self.member_complete_override = QCheckBox(
            "我确认这份名单已经滚动到底、包含全部成员（人工确认会写进报表备注）"
        )
        self.member_complete_override.setToolTip(
            "只用于 OCR 没识别出总人数或没识别到底部提示的情况。"
            "勾选后报表会标注“人工确认完整”，缺勤结论请自行再核对一次名单。"
        )
        outer.addWidget(self.member_complete_override)
        self.member_review_table = QTableWidget(0, 8)
        self.member_review_table.setHorizontalHeaderLabels(
            ["序号", "成员（可改）", "职业（可改）", "总战力（可改）", "加入时间", "上次在线", "置信度", "提示"]
        )
        self.member_review_table.verticalHeader().setVisible(False)
        self.member_review_table.horizontalHeader().setStretchLastSection(True)
        for column, width in ((0, 62), (1, 190), (2, 100), (3, 120), (4, 110), (5, 110), (6, 90)):
            self.member_review_table.setColumnWidth(column, width)
        outer.addWidget(self.member_review_table, 1)
        row = QHBoxLayout()
        back = QPushButton("← 重新抓取成员")
        back.clicked.connect(self._restart_member_scan)
        row.addWidget(back)
        jump = QPushButton("跳到下一条建议核对")
        jump.clicked.connect(self._jump_to_next_suspicious)
        row.addWidget(jump)
        row.addStretch(1)
        self.confirm_member_button = QPushButton("确认名单，去切数据详情 →")
        self.confirm_member_button.setObjectName("Primary")
        self.confirm_member_button.clicked.connect(self._confirm_member_review)
        row.addWidget(self.confirm_member_button)
        outer.addLayout(row)
        return page

    def _build_page_switch(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(30, 26, 30, 24)
        outer.setSpacing(16)
        outer.addLayout(
            self._page_header(
                "第 3 步 · 手动切换到俱乐部数据详情",
                "成员名单已经抓取完成。接下来只需要你切一次页面，工具会自动完成三组榜单。",
            )
        )
        card, box = self._card()
        box.addWidget(self._section_title("请在游戏中完成"))
        steps = QLabel(
            "1. 返回游戏，打开“俱乐部数据详情”。\n"
            "2. 确认页面显示的是“上期战报”，顶部能看到“战略 / 输出 / 治疗”筛选框和排行榜表格。\n"
            "3. 不要展开下拉菜单；工具会自己点开并依次切换三项。\n"
            "4. 回到本窗口，点击下面的“开始抓取三组榜单”。"
        )
        steps.setWordWrap(True)
        steps.setStyleSheet("font-size:14px;line-height:190%;color:#4a3222;")
        box.addWidget(steps)
        warn = QLabel(
            "抓取开始后请勿移动鼠标、点击或按键。工具会激活游戏窗口并自动滚动；"
            "需要中止时按 F8，或点击界面上的“停止抓取”。"
        )
        warn.setObjectName("Warn")
        warn.setWordWrap(True)
        box.addWidget(warn)
        outer.addWidget(card)
        outer.addStretch(1)
        row = QHBoxLayout()
        back = QPushButton("← 返回成员核对")
        back.clicked.connect(lambda: self._set_step(1))
        row.addWidget(back)
        row.addStretch(1)
        self.start_battle_button = QPushButton("开始抓取三组榜单")
        self.start_battle_button.setObjectName("Primary")
        self.start_battle_button.clicked.connect(self._confirm_and_scan_battle)
        row.addWidget(self.start_battle_button)
        outer.addLayout(row)
        return page

    def _build_page_battle(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(30, 26, 30, 24)
        outer.setSpacing(14)
        outer.addLayout(
            self._page_header(
                "第 4 步 · 正在抓取三组榜单",
                "每换一个榜都会先回到顶部，再一小段一小段往下拖，边拖边截图；"
                "是否抓完以右侧滚动条落到最底部为准。",
            )
        )
        card, box = self._card()
        self.mode_labels: dict[str, QLabel] = {}
        row = QHBoxLayout()
        for mode, label in (("strategy", "战略"), ("output", "输出"), ("healing", "治疗")):
            item = QLabel(f"○ {label}")
            item.setStyleSheet(
                "background:#f3e7d3;border:1px solid #ddc6a5;border-radius:8px;"
                "padding:10px 18px;font-size:14px;font-weight:700;color:#8a6a49;"
            )
            row.addWidget(item)
            self.mode_labels[mode] = item
        row.addStretch(1)
        box.addLayout(row)
        self.battle_progress = QProgressBar()
        self.battle_progress.setRange(0, 0)
        box.addWidget(self.battle_progress)
        box.addWidget(
            QLabel(
                "提示：游戏切榜后会自动回到顶部，这是正常现象；工具也会先主动回顶。\n"
                "抓取期间请不要移动鼠标、点击或按键，按 F8 可随时停止。"
            )
        )
        outer.addWidget(card)
        self.battle_log = QPlainTextEdit()
        self.battle_log.setReadOnly(True)
        outer.addWidget(self.battle_log, 1)
        row2 = QHBoxLayout()
        row2.addStretch(1)
        self.stop_button = QPushButton("停止抓取（F8）")
        self.stop_button.setObjectName("Danger")
        self.stop_button.clicked.connect(self._stop_scan)
        row2.addWidget(self.stop_button)
        outer.addLayout(row2)
        return page

    def _build_page_result(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(30, 26, 30, 24)
        outer.setSpacing(12)
        outer.addLayout(
            self._page_header(
                "第 5 步 · 核对并导出",
                "“已出勤”表示在三组榜单中至少命中一次；“缺勤”只在三榜完整且名单抓全时成立。",
            )
        )
        card, box = self._card()
        metrics = QHBoxLayout()
        self.metric_values: dict[str, QLabel] = {}
        for key, label in (
            ("members", "成员"),
            ("present", "已出勤"),
            ("absent", "缺勤"),
            ("pending", "待核对"),
            ("rate", "出勤率"),
            ("complete", "数据校验"),
        ):
            holder = QVBoxLayout()
            value = QLabel("—")
            value.setObjectName("MetricValue")
            caption = QLabel(label)
            caption.setObjectName("MetricLabel")
            holder.addWidget(value)
            holder.addWidget(caption)
            metrics.addLayout(holder)
            self.metric_values[key] = value
        box.addLayout(metrics)
        outer.addWidget(card)

        title_row = QHBoxLayout()
        title_row.addWidget(self._section_title("待核对项目"))
        title_row.addStretch(1)
        self.output_label = QLabel("")
        self.output_label.setStyleSheet("color:#7b5c44;font-size:11px;")
        title_row.addWidget(self.output_label)
        outer.addLayout(title_row)

        self.review_table = QTableWidget(0, 4)
        self.review_table.setHorizontalHeaderLabels(["类型", "名称", "原因", "指派给成员"])
        self.review_table.verticalHeader().setVisible(False)
        self.review_table.horizontalHeader().setStretchLastSection(True)
        self.review_table.setColumnWidth(0, 110)
        self.review_table.setColumnWidth(1, 190)
        self.review_table.setColumnWidth(2, 360)
        self.review_table.setMinimumHeight(180)
        outer.addWidget(self.review_table, 1)

        note = QLabel(
            "如果角色名被 OCR 识别错，或游戏名与成员名不同，可在“指派给成员”中选择正确成员，"
            "然后点击“应用修正并重新生成”。无法确认的项目保持“待核对”，不会计入缺勤。"
        )
        note.setObjectName("Hint")
        note.setWordWrap(True)
        outer.addWidget(note)
        self.battle_complete_override = QCheckBox(
            "我确认三组榜单都已经拖到最底部（仅在工具没判断到底时使用）"
        )
        self.battle_complete_override.setToolTip(
            "工具用右侧滚动条滑块是否落底来判断。如果滑块被遮住或识别失败，"
            "你亲眼确认已经拖到底时可以勾选；勾选后报表会注明“人工确认完整”。"
        )
        outer.addWidget(self.battle_complete_override)

        row = QHBoxLayout()
        self.edit_members_button = QPushButton("返回成员核对")
        self.edit_members_button.clicked.connect(self._edit_members_again)
        row.addWidget(self.edit_members_button)
        self.rebuild_button = QPushButton("应用修正并重新生成")
        self.rebuild_button.clicked.connect(self._rebuild_with_aliases)
        row.addWidget(self.rebuild_button)
        self.open_excel_button = QPushButton("打开 Excel")
        self.open_excel_button.setObjectName("Primary")
        self.open_excel_button.clicked.connect(self._open_excel)
        row.addWidget(self.open_excel_button)
        self.open_dir_button = QPushButton("打开输出文件夹")
        self.open_dir_button.clicked.connect(self._open_output_dir)
        row.addWidget(self.open_dir_button)
        row.addStretch(1)
        restart = QPushButton("重新开始")
        restart.clicked.connect(self._restart)
        row.addWidget(restart)
        outer.addLayout(row)
        return page

    def _section_title(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("SectionTitle")
        return label

    def _set_step(self, index: int) -> None:
        for position, label in enumerate(self.step_labels):
            base = label.text().replace("✓  ", "", 1)
            if position < index:
                label.setObjectName("StepDone")
                label.setText("✓  " + base)
            elif position == index:
                label.setObjectName("StepActive")
                label.setText(base)
            else:
                label.setObjectName("StepTodo")
                label.setText(base)
            label.style().unpolish(label)
            label.style().polish(label)
        self.pages.setCurrentIndex(min(index, self.pages.count() - 1))
        if index in (2, 4):
            # 需要用户手动操作（切页面 / 看报表）时，把自己拉到最前面并闪任务栏。
            self._bring_to_front()

    def _bring_to_front(self) -> None:
        """把向导窗口提到游戏窗口前面，并在任务栏闪一下。"""
        try:
            if self.isMinimized():
                self.showNormal()
            if not self.isActiveWindow():
                QApplication.beep()
            QApplication.alert(self, 0)
            self.raise_()
            self.activateWindow()
            _force_foreground(int(self.winId()))
        except Exception:
            pass

    def _begin_scan(self, label: str) -> None:
        """抓取开始：任务栏进度条 + 最小化自己。

        抓取时工具必须让位给游戏窗口（否则截到的是工具自己），
        但窗口一躲起来用户就以为“点了没反应”，所以用任务栏进度和标题说明状态。
        """
        try:
            self.setWindowTitle(f"{self._base_title} — {label}（按 F8 停止）")
            self.taskbar.indeterminate(int(self.winId()))
            QApplication.beep()
            self.showMinimized()
        except Exception:
            pass

    def _end_scan(self) -> None:
        try:
            self.taskbar.clear(int(self.winId()))
            self.setWindowTitle(self._base_title)
            self.showNormal()
        except Exception:
            pass

    def _detect_window(self) -> None:
        try:
            window = find_game_window()
            self.window_status.setText(
                f"游戏窗口：{window.title}　|　{window.width} × {window.height}"
            )
            self.window_status.setStyleSheet("color:#2f6b42;font-weight:700;")
        except Exception as exc:
            self.window_status.setText(f"游戏窗口：{exc}")
            self.window_status.setStyleSheet("color:#9a342a;font-weight:700;")

    def _choose_output_dir(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self, "选择输出目录", self.output_edit.text() or str(APP_DIR)
        )
        if directory:
            self.output_edit.setText(directory)

    def _confirm(self, title: str, text: str) -> bool:
        return (
            QMessageBox.question(
                self,
                title,
                text,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    def _scan_running(self) -> bool:
        return bool(self.thread and self.thread.isRunning())

    def _confirm_and_scan_members(self) -> None:
        if self._scan_running():
            QMessageBox.information(
                self,
                "正在抓取",
                "上一轮抓取还没结束（任务栏上有进度条）。\n"
                "请等它跑完，或按 F8 停止后再试。",
            )
            return
        if not self._confirm(
            "开始抓取成员名单",
            "成员页通常需要 1–3 分钟，请耐心等待。\n\n"
            "请确认：\n"
            "• 游戏已打开“成员管理 → 成员信息”\n"
            "• 列表在顶部\n"
            "• 开始后不要移动鼠标或按键\n\n"
            "现在开始吗？",
        ):
            return
        self.member_log.clear()
        self.member_summary.setText("")
        self.member_next_button.setEnabled(False)
        self.start_member_button.setEnabled(False)
        self.detect_button.setEnabled(False)
        self.member_scan = None
        self.battle_scan = None
        self.build_result = None
        self.user_aliases = {}
        self.user_aliases = {}
        self.stop_event.clear()
        self._set_step(0)
        worker = MemberWorker(APP_DIR / "work" / "scan_frames", self.stop_event)
        worker.message.connect(self._append_member_log)
        worker.done.connect(self._member_done)
        worker.failed.connect(self._scan_failed)
        self._begin_scan("正在抓取成员名单")
        self._start_worker(worker)

    def _member_done(self, scan: MemberScan) -> None:
        self.member_scan = scan
        self.start_member_button.setEnabled(True)
        self.detect_button.setEnabled(True)
        self._end_scan()
        self._bring_to_front()
        declared = scan.declared_total
        text = (
            f"抓取完成：{len(scan.members)} 人"
            + (f" / 界面 {declared} 人" if declared else "")
            + (
                f"　在线 {scan.online_count}，容量 {scan.capacity}"
                if scan.online_count is not None
                else ""
            )
        )
        if scan.complete:
            text += "　✓ 名单完整"
            self.member_summary.setStyleSheet("color:#2f6b42;font-weight:700;")
            self.member_next_button.setEnabled(True)
            QMessageBox.information(
                self,
                "成员名单抓取完成",
                text + "\n\n下一步：请核对高亮显示的姓名，确认无误后再去抓战报。",
            )
        else:
            text += "　⚠ 名单可能不完整，请查看日志后重抓"
            self.member_summary.setStyleSheet("color:#9a342a;font-weight:700;")
            self.member_next_button.setEnabled(True)
            QMessageBox.warning(
                self,
                "成员名单未通过校验",
                text
                + "\n\n请确认列表在最顶部、成员页没有被弹窗遮挡。"
                "你可以先核对已识别成员，也可以返回重新抓取。",
            )
        self.member_summary.setText(text)
        self._append_member_log(text)
        self._show_member_review()

    def _show_member_review(self) -> None:
        if not self.member_scan:
            return
        self._populate_member_review()
        self._set_step(1)

    def _populate_member_review(self) -> None:
        scan = self.member_scan
        if not scan:
            return
        self.member_review_table.setRowCount(len(scan.members))
        self.member_complete_override.setChecked(False)
        self.suspicious_rows = []
        for row, member in enumerate(scan.members):
            name_item = QTableWidgetItem(member.name)
            school_item = QTableWidgetItem(member.school)
            power_item = QTableWidgetItem("" if member.power is None else str(member.power))
            # 核对页只做“提示”，宁可多标几行；是否降级成待核对由 analysis 里的阈值决定。
            confidence = member.confidence or 0.0
            low_confidence = confidence < 0.99
            suspicious = low_confidence or len(match_key(member.name)) <= 1
            reason = []
            if low_confidence:
                reason.append("置信度偏低")
            if len(match_key(member.name)) <= 1:
                reason.append("名字过短")
            alt = member.raw.get("name_alt")
            if alt:
                reason.append(f"另一识别：{alt}")
            cells = [
                QTableWidgetItem("" if member.seq is None else str(member.seq)),
                name_item,
                school_item,
                power_item,
                QTableWidgetItem(member.joined_raw),
                QTableWidgetItem(member.last_online),
                QTableWidgetItem(f"{confidence:.1%}"),
                QTableWidgetItem("、".join(reason) or "—"),
            ]
            for column, item in enumerate(cells):
                if column in {0, 4, 5, 6, 7}:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if suspicious and column in {1, 2, 3, 7}:
                    item.setBackground(QColor("#fff0c7"))
                self.member_review_table.setItem(row, column, item)
            if suspicious:
                self.suspicious_rows.append(row)
        declared = scan.declared_total
        self.member_review_status.setText(
            f"已识别 {len(scan.members)} 人"
            + (f" / 界面 {declared} 人" if declared else "")
            + f"；建议核对 {len(self.suspicious_rows)} 条。"
            + ("" if scan.complete else "　⚠ 名单未通过完整性校验。")
        )
        self.member_review_status.setStyleSheet(
            "color:#2f6b42;font-weight:700;"
            if scan.complete
            else "color:#9a342a;font-weight:700;"
        )
        self._jump_index = -1

    def _jump_to_next_suspicious(self) -> None:
        rows = getattr(self, "suspicious_rows", [])
        if not rows:
            QMessageBox.information(self, "没有建议核对项", "当前名单没有需要重点核对的行。")
            return
        self._jump_index = (getattr(self, "_jump_index", -1) + 1) % len(rows)
        row = rows[self._jump_index]
        self.member_review_table.selectRow(row)
        self.member_review_table.scrollToItem(
            self.member_review_table.item(row, 1),
            QAbstractItemView.ScrollHint.PositionAtCenter,
        )
        self.member_review_table.editItem(self.member_review_table.item(row, 1))

    def _confirm_member_review(self) -> None:
        scan = self.member_scan
        if not scan:
            return
        edited = []
        old_names = [member.name for member in scan.members]
        for row, member in enumerate(scan.members):
            name_item = self.member_review_table.item(row, 1)
            school_item = self.member_review_table.item(row, 2)
            power_item = self.member_review_table.item(row, 3)
            name = display_name(name_item.text()) if name_item else member.name
            if not name:
                QMessageBox.warning(self, "姓名不能为空", f"第 {row + 1} 行的成员姓名为空。")
                return
            if name != member.name:
                member.raw.setdefault("ocr_name", member.name)
                member.raw["manual_edit"] = True
                member.name = name
            if school_item:
                member.school = normalize_school(school_item.text())
            if power_item:
                member.power = parse_int(power_item.text())
            edited.append(member)
        keys = [match_key(member.name) for member in edited]
        duplicates = sorted({name for name in keys if keys.count(name) > 1})
        if duplicates:
            QMessageBox.warning(
                self,
                "存在重复姓名",
                "以下姓名标准化后重复，请先修改：\n" + "、".join(duplicates),
            )
            return
        # 人工确认只写独立标记，不覆盖自动校验结果。
        scan.assumed_complete = bool(self.member_complete_override.isChecked())
        if any(member.name != old for member, old in zip(edited, old_names)):
            self.user_aliases = {}
        if not scan.complete and not scan.assumed_complete:
            if not self._confirm(
                "名单未通过完整性校验",
                "当前名单人数与界面总人数不一致，或没有滚动到底。\n\n"
                "继续生成时，未命中战报的成员会标记为“待核对”，不会算作缺勤。\n\n"
                "仍然继续吗？",
            ):
                return
        if self.battle_scan and self.build_result:
            try:
                self.build_result = run_live_build(
                    scan,
                    self.battle_scan,
                    output=self._output_excel_path(),
                    club=self.club_edit.text().strip(),
                    week=self.week_edit.text().strip(),
                    report_date=self.date_edit.date().toString("yyyy-MM-dd"),
                    aliases=self.user_aliases,
                )
            except Exception as exc:
                QMessageBox.critical(self, "重新生成失败", str(exc))
                return
            self._populate_result()
            self._set_step(4)
        else:
            self._set_step(2)

    def _edit_members_again(self) -> None:
        if not self.member_scan:
            return
        self._populate_member_review()
        self._set_step(1)

    def _restart_member_scan(self) -> None:
        self.member_scan = None
        self.member_summary.setText("")
        self.member_next_button.setEnabled(False)
        self._set_step(0)

    def _confirm_and_scan_battle(self) -> None:
        if self._scan_running():
            QMessageBox.information(
                self,
                "正在抓取",
                "上一轮抓取还没结束（任务栏上有进度条）。\n"
                "请等它跑完，或按 F8 停止后再试。",
            )
            return
        if not self.member_scan:
            QMessageBox.warning(
                self,
                "还没有成员名单",
                "请先回到第 1 步抓取成员名单，再来抓三组榜单。",
            )
            return
        if not self._confirm(
            "开始抓取三组榜单",
            "请确认游戏已经停留在“俱乐部数据详情”页面。\n\n"
            "三组榜单通常需要 3–7 分钟。\n"
            "工具会自动切换战略 / 输出 / 治疗并滚动到底。\n"
            "开始后不要移动鼠标或按键；按 F8 可紧急停止。\n\n"
            "开始后本窗口会自动最小化，任务栏上有进度条；抓完会自动弹回来。\n\n"
            "现在开始吗？",
        ):
            return
        self.battle_log.clear()
        self.build_result = None
        self.battle_complete_override.setChecked(False)
        for mode, label in (("strategy", "战略"), ("output", "输出"), ("healing", "治疗")):
            self.mode_labels[mode].setText(f"○ {label}")
        self.start_battle_button.setEnabled(False)
        self.stop_event.clear()
        self._set_step(3)
        output = self._output_excel_path()
        worker = BattleWorker(
            APP_DIR / "work" / "scan_frames",
            self.stop_event,
            club=self.club_edit.text().strip(),
            week=self.week_edit.text().strip(),
            report_date=self.date_edit.date().toString("yyyy-MM-dd"),
            output=output,
            member_scan=self.member_scan,
        )
        worker.message.connect(self._append_battle_log)
        worker.done.connect(self._battle_done)
        worker.failed.connect(self._scan_failed)
        self._begin_scan("正在抓取三组榜单")
        self._start_worker(worker)

    def _battle_done(self, scan: BattleScan, result: LiveBuildResult) -> None:
        self.battle_scan = scan
        self.build_result = result
        self.start_battle_button.setEnabled(True)
        self._end_scan()
        for mode, label in (("strategy", "战略"), ("output", "输出"), ("healing", "治疗")):
            count = scan.mode_counts.get(mode, 0)
            if scan.mode_failed.get(mode):
                mark = "✗"
            elif scan.mode_complete.get(mode):
                mark = "✓"
            else:
                mark = "⚠"
            self.mode_labels[mode].setText(f"{mark} {label} {count} 人")
        self._populate_result()
        self._set_step(4)
        self._bring_to_front()
        QMessageBox.information(
            self,
            "生成完成",
            f"已生成：\n{result.output}\n\nCSV 原始数据在同一个文件夹。\n"
            "请先核对表格中的“待核对”项目。",
        )

    def _scan_failed(self, message: str) -> None:
        self.start_member_button.setEnabled(True)
        self.start_battle_button.setEnabled(bool(self.member_scan))
        self.detect_button.setEnabled(True)
        self._end_scan()
        self._bring_to_front()
        self._append_member_log(f"[停止/错误] {message}")
        self._append_battle_log(f"[停止/错误] {message}")
        for mode, label in (("strategy", "战略"), ("output", "输出"), ("healing", "治疗")):
            if self.mode_labels[mode].text().startswith("●"):
                self.mode_labels[mode].setText(f"○ {label} 未完成")
        if "停止" in message or "F8" in message:
            QMessageBox.warning(self, "已停止", message)
        else:
            QMessageBox.critical(self, "抓取失败", message)
        if not self.member_scan:
            self._set_step(0)
        elif self.pages.currentIndex() == 3:
            self._set_step(2)
        else:
            self._set_step(1)

    def _start_worker(self, worker: QObject) -> None:
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.done.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.done.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(self._thread_finished)
        thread.finished.connect(thread.deleteLater)
        self.thread = thread
        self.worker = worker
        thread.start()

    def _thread_finished(self) -> None:
        if self.sender() is not None and self.thread is not self.sender():
            return
        self.thread = None
        self.worker = None

    def _stop_scan(self) -> None:
        self.stop_event.set()
        self._append_battle_log("已请求停止，正在等待当前截图结束…")

    def _append_member_log(self, message: str) -> None:
        self.member_log.appendPlainText(message)

    def _append_battle_log(self, message: str) -> None:
        self.battle_log.appendPlainText(message)
        for mode, label in (("strategy", "战略"), ("output", "输出"), ("healing", "治疗")):
            if message.startswith(f"正在抓取“{label}”"):
                self.mode_labels[mode].setText(f"● {label} 抓取中")
                self.mode_labels[mode].setStyleSheet(
                    "background:#f7e2bb;border:1px solid #c69548;border-radius:8px;"
                    "padding:10px 18px;font-size:14px;font-weight:700;color:#7a4d12;"
                )

    def _populate_result(self) -> None:
        result = self.build_result
        if not result:
            return
        analysis = result.analysis
        overview = analysis.overview
        rate = overview.get("出勤率")
        values = {
            "members": str(len(analysis.members)),
            "present": str(overview.get("已出勤人数", 0)),
            "absent": str(overview.get("缺勤人数", 0)),
            "pending": str(overview.get("待核对人数", 0)),
            "rate": "—" if rate is None else f"{rate:.0%}",
            "complete": "完整" if analysis.battle_complete and analysis.roster_complete else "不完整",
        }
        for key, value in values.items():
            self.metric_values[key].setText(value)
        self.metric_values["absent"].setStyleSheet("color:#9a342a;font-size:24px;font-weight:700;")
        self.metric_values["present"].setStyleSheet("color:#2f6b42;font-size:24px;font-weight:700;")
        self.metric_values["pending"].setStyleSheet("color:#8a5b00;font-size:24px;font-weight:700;")
        self.output_label.setText(str(result.output))
        self._populate_review()

    def _populate_review(self) -> None:
        result = self.build_result
        if not result:
            return
        analysis = result.analysis
        rows: list[tuple[str, str, str, str | None]] = []
        for item in analysis.compared:
            if item.attendance != "待核对":
                continue
            if item.war is not None:
                rows.append(
                    (
                        "模糊匹配" if item.match_type == "fuzzy" else "榜单角色",
                        item.war.name,
                        item.note or item.ocr_note or "姓名与名单不完全一致",
                        item.member.name if item.match_type == "fuzzy" else None,
                    )
                )
            else:
                rows.append(
                    (
                        "名单成员",
                        item.member.name,
                        item.ocr_note or "未命中三组榜单，需确认姓名是否正确",
                        None,
                    )
                )
        for war in analysis.unmatched_war:
            rows.append(
                (
                    "榜单角色",
                    war.name,
                    f"不在成员名单中（俱乐部：{war.club or '未识别'}）",
                    None,
                )
            )
        self.review_table.setRowCount(len(rows))
        self.review_table.clearSpans()
        self.review_names: list[str | None] = []
        self.review_meta = []
        member_names = [member.name for member in analysis.members]
        for index, (kind, name, reason, suggested) in enumerate(rows):
            for column, value in enumerate((kind, name, reason)):
                cell = QTableWidgetItem(value)
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.review_table.setItem(index, column, cell)
            self.review_meta.append((kind, name))
            if kind == "名单成员":
                # 这一行是名单里的人、三榜都没出现；名字对不对只有你知道，
                # 所以给一个“姓名无误”的勾选，勾了按缺勤算；名字错了回第 2 步改。
                check = QCheckBox("姓名无误，按缺勤算")
                check.setChecked(bool(
                    next(
                        (
                            member.raw.get("attendance_confirmed")
                            for member in analysis.members
                            if member.name == name
                        ),
                        False,
                    )
                ))
                check.setToolTip(
                    "勾选表示：这个名字识别正确，他确实没参加本次领地战，判定为缺勤。\n"
                    "如果名字识别错了，请点“返回成员核对”在第 2 步直接改。"
                )
                self.review_table.setCellWidget(index, 3, check)
                self.review_names.append(None)
            else:
                combo = QComboBox()
                combo.addItem("（保持待核对）", None)
                for member_name in member_names:
                    combo.addItem(member_name, member_name)
                self.review_names.append(name)
                self.review_table.setCellWidget(index, 3, combo)
            if suggested:
                # 不预选：预选会在“什么都不改、直接重新生成”时把模糊匹配升格成出勤。
                reason_cell = self.review_table.item(index, 2)
                if reason_cell:
                    reason_cell.setText(
                        f"{reason}（建议：{suggested}，确认是同一人后请在下拉框手动选择）"
                    )
        if not rows:
            self.review_table.setRowCount(1)
            self.review_table.setSpan(0, 0, 1, 4)
            item = QTableWidgetItem("没有待核对项目，三组榜单与成员名单匹配良好。")
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.review_table.setItem(0, 0, item)

    def _rebuild_with_aliases(self) -> None:
        if not (self.member_scan and self.battle_scan and self.build_result):
            return
        aliases: dict[str, str] = dict(self.user_aliases)
        for index, name in enumerate(getattr(self, "review_names", [])):
            if not name:
                continue
            combo = self.review_table.cellWidget(index, 3)
            if not isinstance(combo, QComboBox):
                continue
            if combo.currentData():
                aliases[name] = str(combo.currentData())
            else:
                # 改回“保持待核对”时要能撤销之前建立的指派。
                aliases.pop(name, None)
        self.user_aliases = dict(aliases)
        confirmed = self._collect_confirmed()
        if self.battle_complete_override.isChecked() and self.battle_scan:
            failed = battle_override_blockers(self.battle_scan)
            if failed:
                QMessageBox.warning(
                    self,
                    "不能确认完整",
                    "以下榜单没有成功抓取，不能只靠勾选确认为完整："
                    + "、".join(MODE_LABELS.get(item, item) for item in failed)
                    + "。请重新抓取战报。",
                )
                return
            self.battle_scan.assumed_complete = True
        elif self.battle_scan:
            # 取消勾选要真正撤销“人工确认”，不能留下上次的标记。
            self.battle_scan.assumed_complete = False
        try:
            result = run_live_build(
                self.member_scan,
                self.battle_scan,
                output=self._output_excel_path(),
                club=self.club_edit.text().strip(),
                week=self.week_edit.text().strip(),
                report_date=self.date_edit.date().toString("yyyy-MM-dd"),
                aliases=aliases,
            )
        except Exception as exc:
            QMessageBox.critical(self, "重新生成失败", str(exc))
            return
        self.build_result = result
        self._populate_result()
        if not aliases and not confirmed:
            QMessageBox.information(
                self, "已重新生成", "没有选择新的指派，报表已按当前数据重新生成。"
            )
        else:
            QMessageBox.information(
                self,
                "已应用修正",
                f"已建立 {len(aliases)} 条姓名指派，确认 {len(confirmed)} 条名单姓名，报表已更新。",
            )

    def _collect_confirmed(self) -> set[str]:
        """把第 5 步“姓名无误”的勾选写回成员，返回确认过的姓名集合。"""
        if not self.member_scan:
            return set()
        confirmed: set[str] = set()
        for index, (kind, name) in enumerate(getattr(self, "review_meta", [])):
            if kind != "名单成员":
                continue
            widget = self.review_table.cellWidget(index, 3)
            if isinstance(widget, QCheckBox) and widget.isChecked():
                confirmed.add(name)
        for member in self.member_scan.members:
            member.raw["attendance_confirmed"] = member.name in confirmed
        return confirmed

    def _output_excel_path(self) -> Path:
        directory = Path(self.output_edit.text().strip() or APP_DIR / "outputs")
        week = self.week_edit.text().strip() or "本期"
        safe_week = "".join(char for char in week if char not in '\\/:*?"<>|')
        # 带上生成时间，避免同一周次多次生成时静默覆盖上一份报表。
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        return directory / f"领地战成员对比_{safe_week}_{stamp}.xlsx"

    def _open_excel(self) -> None:
        if self.build_result and self.build_result.output.exists():
            os.startfile(self.build_result.output)  # type: ignore[attr-defined]

    def _open_output_dir(self) -> None:
        directory = Path(self.output_edit.text().strip() or APP_DIR / "outputs")
        directory.mkdir(parents=True, exist_ok=True)
        os.startfile(directory)  # type: ignore[attr-defined]

    def _restart(self) -> None:
        if self._scan_running():
            return
        self.member_scan = None
        self.battle_scan = None
        self.build_result = None
        self.member_log.clear()
        self.battle_log.clear()
        self.member_summary.setText("")
        self.member_next_button.setEnabled(False)
        self.window_status.setText("游戏窗口：未检测")
        self._set_step(0)

    def closeEvent(self, event) -> None:
        if self._scan_running():
            answer = QMessageBox.question(
                self,
                "抓取仍在进行",
                "关闭窗口会停止抓取，确定要退出吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.stop_event.set()
            if self.thread:
                # worker.done → thread.quit 是排队到 GUI 事件循环的；
                # 这里阻塞等待会让 quit 永远送不到，必须先主动 quit，再限时等待。
                self.thread.quit()
                if not self.thread.wait(15_000):
                    QMessageBox.warning(
                        self,
                        "仍在收尾",
                        "最后一帧 OCR 还没有结束，请稍等几秒后再关闭窗口。",
                    )
                    event.ignore()
                    return
        event.accept()


def main() -> None:
    set_dpi_awareness()
    app = QApplication.instance() or QApplication([])
    font = QFont("Microsoft YaHei UI", 10)
    app.setFont(font)
    icon_path = APP_DIR / "app.ico"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    window = Wizard()
    window.show()
    raise SystemExit(app.exec())


if __name__ == "__main__":
    main()
