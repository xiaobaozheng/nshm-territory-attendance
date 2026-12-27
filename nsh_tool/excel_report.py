from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import ColorScaleRule, DataBarRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from .analysis import Analysis, ComparedMember, seq_order


COLORS = {
    "ink": "2B1A12",
    "brown": "4A2B1B",
    "brown_2": "6A422B",
    "gold": "C8A15A",
    "gold_light": "E7CF9D",
    "cream": "F7F1E5",
    "cream_2": "EFE3CE",
    "green": "DDEFD9",
    "green_text": "28623B",
    "red": "F6D9D5",
    "red_text": "9A342A",
    "yellow": "FFF0C7",
    "yellow_text": "7A5A00",
    "gray": "ECECEC",
    "white": "FFFFFF",
}

FONT_NAME = "微软雅黑"


def _fill(color: str) -> PatternFill:
    return PatternFill("solid", fgColor=color)


def _font(
    *,
    size: int = 10,
    bold: bool = False,
    color: str = COLORS["ink"],
) -> Font:
    return Font(name=FONT_NAME, size=size, bold=bold, color=color)


def _center(wrap: bool = False) -> Alignment:
    return Alignment(horizontal="center", vertical="center", wrap_text=wrap)


def _left(wrap: bool = False) -> Alignment:
    return Alignment(horizontal="left", vertical="center", wrap_text=wrap)


THIN = Side(style="thin", color="D9C8A9")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _title(ws: Worksheet, title: str, subtitle: str, last_column: int) -> None:
    ws.sheet_view.showGridLines = False
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_column)
    cell = ws.cell(1, 1, title)
    cell.font = _font(size=22, bold=True, color=COLORS["cream"])
    cell.fill = _fill(COLORS["brown"])
    cell.alignment = _left()
    ws.row_dimensions[1].height = 42

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=last_column)
    cell = ws.cell(2, 1, subtitle)
    cell.font = _font(size=10, color=COLORS["cream_2"])
    cell.fill = _fill(COLORS["brown"])
    cell.alignment = _left()
    ws.row_dimensions[2].height = 24


def _section(ws: Worksheet, row: int, text: str, last_column: int) -> None:
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=last_column)
    cell = ws.cell(row, 1, text)
    cell.font = _font(size=12, bold=True, color=COLORS["brown"])
    cell.fill = _fill(COLORS["gold_light"])
    cell.alignment = _left()
    ws.row_dimensions[row].height = 25


def _header_row(ws: Worksheet, row: int, headers: list[str]) -> None:
    for column, value in enumerate(headers, start=1):
        cell = ws.cell(row, column, value)
        cell.font = _font(size=9, bold=True, color=COLORS["cream"])
        cell.fill = _fill(COLORS["brown_2"])
        cell.alignment = _center(wrap=True)
        cell.border = BORDER
    ws.row_dimensions[row].height = 34


def _write_row(
    ws: Worksheet,
    row: int,
    values: Iterable[Any],
    *,
    number_formats: dict[int, str] | None = None,
    alignments: dict[int, Alignment] | None = None,
) -> None:
    number_formats = number_formats or {}
    alignments = alignments or {}
    striped = _fill(COLORS["cream"]) if row % 2 == 0 else _fill(COLORS["white"])
    for column, value in enumerate(values, start=1):
        cell = ws.cell(row, column, value)
        cell.font = _font(size=9)
        cell.fill = striped
        cell.border = BORDER
        cell.alignment = alignments.get(column, _center())
        if column in number_formats:
            cell.number_format = number_formats[column]
    ws.row_dimensions[row].height = 24


def _set_widths(ws: Worksheet, widths: dict[int, float]) -> None:
    for column, width in widths.items():
        ws.column_dimensions[get_column_letter(column)].width = width


def _auto_widths(ws: Worksheet, headers: list[str], start_row: int, end_row: int) -> None:
    for column, header in enumerate(headers, start=1):
        longest = len(str(header)) * 1.8
        for row in range(start_row, end_row + 1):
            value = ws.cell(row, column).value
            if value is not None:
                length = sum(2 if ord(char) > 127 else 1 for char in str(value))
                longest = max(longest, min(42, length * 1.05))
        ws.column_dimensions[get_column_letter(column)].width = max(9, longest + 3)


def _status_fill(status: str) -> tuple[PatternFill, Font]:
    if status in {"已参战", "已出勤"}:
        return _fill(COLORS["green"]), _font(size=9, bold=True, color=COLORS["green_text"])
    if status in {"未参战", "缺勤"}:
        return _fill(COLORS["red"]), _font(size=9, bold=True, color=COLORS["red_text"])
    return _fill(COLORS["yellow"]), _font(size=9, bold=True, color=COLORS["yellow_text"])


def _grade_fill(grade: str) -> tuple[PatternFill, Font]:
    mapping = {
        "核心": ("C6E0B4", "1E5B2A"),
        "优秀": ("DDEBF7", "1F4E78"),
        "稳定": ("FFF2CC", "7F6000"),
        "偏下": ("FCE4D6", "9C4A1A"),
        "待提升": ("F8CBAD", "9C0006"),
        "样本不足": ("E7E6E6", "595959"),
    }
    color, font_color = mapping.get(grade, ("FFFFFF", "666666"))
    return _fill(color), _font(size=9, bold=True, color=font_color)


def _week_label(week: str) -> str:
    return week or "本周期"


def build_excel(
    analysis: Analysis,
    output_path: Path,
    *,
    source_files: list[str] | None = None,
    import_warnings: list[str] | None = None,
    table_audits: list[dict[str, Any]] | None = None,
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    source_files = source_files or []
    import_warnings = import_warnings or []
    table_audits = table_audits or []
    workbook = Workbook()
    workbook.properties.title = "逆水寒领地战成员分析"
    workbook.properties.subject = "领地战战报与俱乐部成员对比"
    workbook.properties.creator = "逆水寒领地战成员分析工具"
    workbook.properties.description = "本地生成，数据不会上传。"

    _build_overview(workbook, analysis, source_files)
    _build_member_comparison(workbook, analysis)
    _build_attendance_rank(workbook, analysis)
    _build_absent(workbook, analysis)
    _build_pending(workbook, analysis)
    _build_battle_detail(workbook, analysis)
    _build_class_summary(workbook, analysis)
    _build_quality(workbook, analysis, import_warnings, table_audits, source_files)
    _build_guide(workbook, analysis)

    workbook.active = 0
    workbook.save(output_path)
    return output_path


def _build_overview(workbook: Workbook, analysis: Analysis, source_files: list[str]) -> None:
    ws = workbook.active
    ws.title = "总览"
    _title(
        ws,
        "逆水寒 · 领地战成员分析",
        f"{analysis.club or '未知俱乐部'}　|　{_week_label(analysis.week)}　|　生成日期 {analysis.report_date}",
        12,
    )
    _section(ws, 4, "核心指标", 12)
    complete = bool(analysis.battle_complete and analysis.roster_complete)
    cards = [
        ("名单已导入", analysis.overview["名单已导入人数"], COLORS["brown"]),
        (
            "界面总人数",
            analysis.overview["俱乐部界面总人数"] or "未识别",
            COLORS["brown"],
        ),
        ("已出勤", analysis.overview.get("已出勤人数", 0), COLORS["green_text"]),
        (
            "缺勤",
            analysis.overview.get("缺勤人数", 0) if complete else "待补齐数据",
            COLORS["red_text"] if complete else COLORS["yellow_text"],
        ),
        ("待核对", analysis.overview.get("待核对人数", 0), COLORS["yellow_text"]),
        (
            "出勤率",
            analysis.overview.get("出勤率") if analysis.overview.get("出勤率") is not None else "—",
            COLORS["brown"],
        ),
        (
            "平均综合评分",
            analysis.overview["平均综合评分"],
            COLORS["brown"],
        ),
        (
            "平均总战力",
            analysis.overview["平均总战力"],
            COLORS["brown"],
        ),
    ]
    for index, (label, value, color) in enumerate(cards):
        row = 5 + (index // 4) * 4
        column = 1 + (index % 4) * 3
        ws.merge_cells(start_row=row, start_column=column, end_row=row, end_column=column + 2)
        ws.merge_cells(
            start_row=row + 1,
            start_column=column,
            end_row=row + 2,
            end_column=column + 2,
        )
        label_cell = ws.cell(row, column, label)
        label_cell.font = _font(size=9, bold=True, color=COLORS["cream_2"])
        label_cell.fill = _fill(COLORS["brown_2"])
        label_cell.alignment = _center()
        value_cell = ws.cell(row + 1, column, value)
        value_cell.font = _font(size=21, bold=True, color=color)
        value_cell.fill = _fill(COLORS["cream"])
        value_cell.alignment = _center()
        if label == "出勤率":
            value_cell.number_format = "0.0%"
        elif label == "平均综合评分":
            value_cell.number_format = "0.0"
        elif label == "平均总战力":
            value_cell.number_format = "#,##0"
        for rr in range(row, row + 3):
            for cc in range(column, column + 3):
                ws.cell(rr, cc).border = Border(
                    left=Side(style="thin", color=COLORS["cream_2"]),
                    right=Side(style="thin", color=COLORS["cream_2"]),
                    top=Side(style="thin", color=COLORS["cream_2"]),
                    bottom=Side(style="thin", color=COLORS["cream_2"]),
                )

    note_row = 13
    if not complete:
        ws.merge_cells(start_row=note_row, start_column=1, end_row=note_row, end_column=12)
        note = (
            "重要：本报表数据不完整。战报或成员名单没有通过完整性校验，"
            "未命中成员统一标记为“待核对”，不能直接当作缺勤；请重新抓取后再做处罚或分红判断。"
        )
        note_cell = ws.cell(note_row, 1, note)
        note_cell.font = _font(size=10, bold=True, color=COLORS["red_text"])
        note_cell.fill = _fill(COLORS["yellow"])
        note_cell.alignment = _left(wrap=True)
        ws.row_dimensions[note_row].height = 52
        note_row += 2
    elif analysis.battle_assumed or analysis.roster_assumed:
        ws.merge_cells(start_row=note_row, start_column=1, end_row=note_row, end_column=12)
        assumed = "、".join(
            item
            for item, flag in (
                ("战报", analysis.battle_assumed),
                ("成员名单", analysis.roster_assumed),
            )
            if flag
        )
        note_cell = ws.cell(
            note_row,
            1,
            f"提示：{assumed}的完整性由操作者人工确认，未经自动校验；请保留原始截图备查。",
        )
        note_cell.font = _font(size=10, bold=True, color=COLORS["red_text"])
        note_cell.fill = _fill(COLORS["yellow"])
        note_cell.alignment = _left(wrap=True)
        ws.row_dimensions[note_row].height = 40
        note_row += 2
    else:
        ws.merge_cells(start_row=note_row, start_column=1, end_row=note_row, end_column=12)
        note_cell = ws.cell(
            note_row,
            1,
            "数据完整性检查通过：三组榜单均抓到底且排名连续，成员名单人数与界面一致；出勤结论有效。",
        )
        note_cell.font = _font(size=10, bold=True, color=COLORS["green_text"])
        note_cell.fill = _fill(COLORS["green"])
        note_cell.alignment = _left()
        ws.row_dimensions[note_row].height = 26
        note_row += 2

    _section(ws, note_row, "团队合计（仅统计已匹配成员）", 12)
    summary = [
        ("在线人数", analysis.overview.get("在线人数") or "—"),
        ("成员容量上限", analysis.overview.get("成员界面上限") or "—"),
        ("战报角色数", analysis.overview["战报角色数"]),
        ("战报外角色", analysis.overview["战报外角色数"]),
        ("总击败", analysis.overview["总击败"]),
        ("总助攻", analysis.overview["总助攻"]),
        ("总对玩家伤害", analysis.overview["总对玩家伤害"]),
        ("总治疗", analysis.overview["总治疗"]),
        ("总承伤", analysis.overview["总承伤"]),
    ]
    for index, (label, value) in enumerate(summary):
        row = note_row + 1 + index // 4
        column = 1 + (index % 4) * 3
        ws.merge_cells(start_row=row, start_column=column, end_row=row, end_column=column + 1)
        label_cell = ws.cell(row, column, label)
        label_cell.font = _font(size=9, color=COLORS["brown_2"])
        label_cell.fill = _fill(COLORS["cream"])
        label_cell.alignment = _left()
        value_cell = ws.cell(row, column + 2, value)
        value_cell.font = _font(size=12, bold=True, color=COLORS["brown"])
        value_cell.fill = _fill(COLORS["cream"])
        value_cell.number_format = "#,##0"
        value_cell.alignment = _center()
        for cc in range(column, column + 3):
            ws.cell(row, cc).border = BORDER
        ws.row_dimensions[row].height = 25

    source_row = note_row + 5
    _section(ws, source_row, "数据来源与口径", 12)
    notes = [
        "导入文件：" + ("；".join(Path(item).name for item in source_files) if source_files else "无"),
        "出勤判定：战略/输出/治疗任一张榜单命中即“已出勤”；三榜完整且名单抓全时，均未命中才判“缺勤”。",
        "表现评分：仅在已导入战报角色间做相对百分位，按输出/治疗/承伤定位加权，满分 100。",
        "截图 OCR 结果必须在“数据质量”页复核；低置信度角色名不会自动用于奖惩判断。",
    ]
    for index, text in enumerate(notes, start=1):
        row = source_row + index
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=12)
        cell = ws.cell(row, 1, f"• {text}")
        cell.font = _font(size=9, color=COLORS["brown_2"])
        cell.fill = _fill(COLORS["cream"])
        cell.alignment = _left(wrap=True)
        ws.row_dimensions[row].height = 25
    widths = {index: 10.5 for index in range(1, 13)}
    for column in (3, 6, 9, 12):
        # 团队合计的大数字（总伤害/治疗/承伤都在千万级）需要更宽的列，否则显示成 ####。
        widths[column] = 15
    _set_widths(ws, widths)


def _build_member_comparison(workbook: Workbook, analysis: Analysis) -> None:
    ws = workbook.create_sheet("成员对比")
    headers = [
        "名单序号",
        "成员",
        "服务器",
        "职位",
        "等级",
        "职业",
        "总战力",
        "加入时间",
        "折算加入日期",
        "上次在线",
        "出勤判定",
        "命中榜单",
        "主定位",
        "综合评分",
        "表现评价",
        "策略排名",
        "输出排名",
        "治疗排名",
        "击败",
        "助攻",
        "总贡献",
        "对玩家伤害",
        "对建筑伤害",
        "摧毁核心",
        "治疗",
        "重伤",
        "承伤",
        "KDA",
        "每死输出",
        "数据完整度",
        "匹配方式",
        "备注",
        "OCR提示",
    ]
    _title(
        ws,
        "成员对比",
        "按游戏“成员管理”里的名单序号排序，和游戏内列表一一对应；"
        "空白表示战报中未提供该字段。",
        len(headers),
    )
    _header_row(ws, 3, headers)
    number_formats = {
        1: "0",
        5: "0",
        7: "#,##0",
        14: "0.0",
        19: "#,##0",
        20: "#,##0",
        21: "#,##0",
        22: "#,##0",
        23: "#,##0",
        24: "#,##0",
        25: "#,##0",
        26: "0",
        27: "#,##0",
        28: "0.00",
        29: "#,##0",
        30: "0%",
    }
    report_date = _safe_date(analysis.report_date)
    for index, item in enumerate(seq_order(analysis.compared), start=4):
        war = item.war
        joined_date = ""
        if report_date and item.member.joined_days is not None:
            joined_date = (report_date - timedelta(days=item.member.joined_days)).isoformat()
        values = [
            item.member.seq,
            item.member.name,
            item.member.server,
            item.member.role,
            item.member.level,
            item.member.school,
            item.member.power,
            item.member.joined_raw,
            joined_date,
            item.member.last_online,
            item.attendance,
            "、".join(item.boards),
            item.role_bucket,
            item.score,
            item.grade,
            war.rank_strategy if war else None,
            war.rank_output if war else None,
            war.rank_heal if war else None,
            war.kill if war else None,
            war.assist if war else None,
            war.contribution if war else None,
            war.damage if war else None,
            war.building_damage if war else None,
            war.core_damage if war else None,
            war.heal if war else None,
            war.serious_injury if war else None,
            war.tank if war else None,
            item.kda if war else None,
            item.per_death_damage if war else None,
            item.data_completeness if war else None,
            {
                "exact": "精确",
                "fuzzy": "模糊",
                "ambiguous": "重名待核对",
                "unmatched": "未匹配",
            }.get(item.match_type, item.match_type),
            item.note,
            item.ocr_note,
        ]
        _write_row(
            ws,
            index,
            values,
            number_formats=number_formats,
            alignments={
                1: _center(),
                2: _left(),
                8: _center(),
                9: _center(),
                10: _center(),
                11: _center(),
                12: _center(),
                32: _left(True),
                33: _left(True),
            },
        )
        status_fill, status_font = _status_fill(item.attendance)
        ws.cell(index, 11).fill = status_fill
        ws.cell(index, 11).font = status_font
        if item.grade != "—":
            grade_fill, grade_font = _grade_fill(item.grade)
            ws.cell(index, 15).fill = grade_fill
            ws.cell(index, 15).font = grade_font

    last_row = 3 + len(analysis.compared)
    if last_row >= 4:
        ws.auto_filter.ref = f"A3:AG{last_row}"
        ws.freeze_panes = "C4"
        ws.conditional_formatting.add(
            f"N4:N{last_row}",
            ColorScaleRule(
                start_type="num",
                start_value=0,
                start_color="F8CBAD",
                mid_type="num",
                mid_value=55,
                mid_color="FFE699",
                end_type="num",
                end_value=100,
                end_color="A9D08E",
            ),
        )
        for column_letter, color in (("U", "5B9BD5"), ("Y", "70AD47"), ("AA", "ED7D31")):
            ws.conditional_formatting.add(
                f"{column_letter}4:{column_letter}{last_row}",
                DataBarRule(start_type="num", start_value=0, end_type="max", color=color),
            )
        ws.conditional_formatting.add(
            f"G4:G{last_row}",
            DataBarRule(start_type="num", start_value=0, end_type="max", color="C8A15A"),
        )
    _auto_widths(ws, headers, 4, max(4, last_row))
    for column, width in {
        2: 18,
        8: 12,
        9: 15,
        10: 12,
        12: 14,
        15: 10,
        31: 10,
        32: 32,
        33: 30,
    }.items():
        ws.column_dimensions[get_column_letter(column)].width = width


def _build_attendance_rank(workbook: Workbook, analysis: Analysis) -> None:
    """只列出勤成员的排名，按综合评分从高到低。"""
    ws = workbook.create_sheet("出勤排名")
    headers = [
        "排名",
        "成员",
        "职业",
        "名单序号",
        "综合评分",
        "表现评价",
        "主定位",
        "总战力",
        "策略排名",
        "输出排名",
        "治疗排名",
        "击败",
        "助攻",
        "总贡献",
        "对玩家伤害",
        "治疗",
        "承伤",
    ]
    _title(
        ws,
        "出勤排名",
        "只统计已出勤成员，按综合评分从高到低；分数相同并列；"
        "名单序号与游戏“成员管理”一致。",
        len(headers),
    )
    _header_row(ws, 3, headers)
    players = [item for item in analysis.compared if item.attendance == "已出勤"]
    players.sort(
        key=lambda item: (
            -(item.score if item.score is not None else -1),
            -(item.member.power or 0),
            item.member.seq or 999999,
        )
    )
    if not players:
        ws.merge_cells(start_row=4, start_column=1, end_row=4, end_column=len(headers))
        cell = ws.cell(4, 1, "本次没有已出勤成员。")
        cell.font = _font(size=10, bold=True, color=COLORS["yellow_text"])
        cell.fill = _fill(COLORS["yellow"])
        cell.alignment = _left()
        _auto_widths(ws, headers, 4, 4)
        return

    number_formats = {
        1: "0",
        4: "0",
        5: "0.0",
        8: "#,##0",
        9: "0",
        10: "0",
        11: "0",
        12: "#,##0",
        13: "#,##0",
        14: "#,##0",
        15: "#,##0",
        16: "#,##0",
        17: "#,##0",
    }
    previous_score: float | None = None
    rank = 0
    for offset, item in enumerate(players):
        score_key = round(item.score or 0, 1)
        if score_key != previous_score:
            rank = offset + 1
            previous_score = score_key
        war = item.war
        row = 4 + offset
        values = [
            rank,
            item.member.name,
            item.member.school,
            item.member.seq,
            item.score,
            item.grade,
            item.role_bucket,
            item.member.power,
            war.rank_strategy if war else None,
            war.rank_output if war else None,
            war.rank_heal if war else None,
            war.kill if war else None,
            war.assist if war else None,
            war.contribution if war else None,
            war.damage if war else None,
            war.heal if war else None,
            war.tank if war else None,
        ]
        _write_row(
            ws,
            row,
            values,
            number_formats=number_formats,
            alignments={
                1: _center(),
                2: _left(),
                3: _center(),
                4: _center(),
                6: _center(),
                7: _center(),
            },
        )
        if item.grade != "—":
            grade_fill, grade_font = _grade_fill(item.grade)
            ws.cell(row, 6).fill = grade_fill
            ws.cell(row, 6).font = grade_font

    last_row = 3 + len(players)
    ws.auto_filter.ref = f"A3:Q{last_row}"
    ws.freeze_panes = "C4"
    ws.conditional_formatting.add(
        f"E4:E{last_row}",
        ColorScaleRule(
            start_type="num",
            start_value=0,
            start_color="F8CBAD",
            mid_type="num",
            mid_value=55,
            mid_color="FFE699",
            end_type="num",
            end_value=100,
            end_color="A9D08E",
        ),
    )
    _auto_widths(ws, headers, 4, last_row)
    for column, width in {2: 18, 3: 10, 7: 10}.items():
        ws.column_dimensions[get_column_letter(column)].width = width


def _build_absent(workbook: Workbook, analysis: Analysis) -> None:
    ws = workbook.create_sheet("缺勤名单")
    headers = [
        "名单序号",
        "成员",
        "职业",
        "总战力",
        "职位",
        "加入时间",
        "上次在线",
        "出勤判定",
        "判定依据",
    ]
    _title(
        ws,
        "缺勤名单",
        "只有三组榜单完整且成员名单抓全时，未命中成员才会判定为“缺勤”；"
        "名单序号与游戏“成员管理”一致。",
        len(headers),
    )
    rows = seq_order(item for item in analysis.compared if item.attendance == "缺勤")
    _header_row(ws, 4, headers)
    if not rows:
        ws.merge_cells(start_row=5, start_column=1, end_row=5, end_column=len(headers))
        if analysis.battle_complete and analysis.roster_complete:
            text = "当前没有缺勤成员。"
        elif not analysis.battle_complete:
            text = "战报抓取不完整，系统不输出缺勤结论；请重新抓取三组榜单。"
        else:
            text = (
                "成员名单未抓全，未命中成员只能列为“待核对”，"
                "不能据此判定缺勤；请重新抓取成员名单（并取消勾选“仅显示在线成员”）。"
            )
        cell = ws.cell(5, 1, text)
        cell.font = _font(size=10, bold=True, color=COLORS["yellow_text"])
        cell.fill = _fill(COLORS["yellow"])
        cell.alignment = _left()
    else:
        for index, item in enumerate(rows, start=5):
            values = [
                item.member.seq,
                item.member.name,
                item.member.school,
                item.member.power,
                item.member.role,
                item.member.joined_raw,
                item.member.last_online,
                item.attendance,
                "战略、输出、治疗三组完整榜单中均未找到该角色",
            ]
            _write_row(
                ws,
                index,
                values,
                number_formats={1: "0", 4: "#,##0"},
                alignments={2: _left()},
            )
        ws.auto_filter.ref = f"A4:I{4 + len(rows)}"
        ws.freeze_panes = "A5"
    _auto_widths(ws, headers, 5, max(5, 4 + len(rows)))


def _build_pending(workbook: Workbook, analysis: Analysis) -> None:
    ws = workbook.create_sheet("待确认名单")
    headers = [
        "类型",
        "成员/角色",
        "职业",
        "总战力",
        "当前状态",
        "原因",
        "建议操作",
    ]
    _title(
        ws,
        "待确认名单",
        "数据不完整时，未命中战报的成员会列在这里；同时列出战报中存在但名单未导入的角色。",
        len(headers),
    )
    pending = [item for item in analysis.compared if item.attendance == "待核对"]
    _header_row(ws, 4, headers)
    row = 5
    for item in pending:
        values = [
            "名单成员",
            item.member.name,
            item.member.school,
            item.member.power,
            item.attendance,
            item.ocr_note or item.note or "姓名可能识别错误，或姓名与名单不一致",
            "核对角色名；必要时在工具中建立姓名别名后重新生成",
        ]
        _write_row(
            ws,
            row,
            values,
            number_formats={4: "#,##0"},
            alignments={2: _left()},
        )
        row += 1
    for war in analysis.unmatched_war:
        values = [
            "战报角色",
            war.name,
            war.school,
            None,
            "名单外角色",
            f"俱乐部：{war.club or '未识别'}",
            "补导成员名单；若为对手，检查是否已按目标俱乐部过滤",
        ]
        _write_row(ws, row, values, alignments={2: _left()})
        row += 1
    if row == 5:
        ws.merge_cells(start_row=5, start_column=1, end_row=5, end_column=7)
        cell = ws.cell(5, 1, "没有待确认项。")
        cell.font = _font(size=10, color=COLORS["green_text"])
        cell.fill = _fill(COLORS["green"])
    else:
        ws.auto_filter.ref = f"A4:G{row - 1}"
        ws.freeze_panes = "A5"
    _auto_widths(ws, headers, 5, max(5, row - 1))
    if row > 5:
        ws.column_dimensions["G"].width = 40


def _build_battle_detail(workbook: Workbook, analysis: Analysis) -> None:
    ws = workbook.create_sheet("战报明细")
    headers = [
        "角色",
        "职业",
        "俱乐部",
        "策略排名",
        "输出排名",
        "治疗排名",
        "击败",
        "助攻",
        "总贡献",
        "对玩家伤害",
        "对建筑伤害",
        "摧毁核心",
        "治疗",
        "重伤",
        "承伤",
        "名单匹配",
        "数据来源",
        "OCR置信度",
    ]
    _title(
        ws,
        "战报明细",
        "保留导入的原始战报角色，便于核对匹配结果和 OCR 误差。",
        len(headers),
    )
    matched_by_war = {
        id(item.war): item.member.name
        for item in analysis.compared
        if item.war is not None
    }
    _header_row(ws, 3, headers)
    rows = sorted(
        analysis.war_rows,
        key=lambda row: (
            row.rank_strategy or 9999,
            row.rank_output or 9999,
            row.rank_heal or 9999,
            row.name,
        ),
    )
    for index, war in enumerate(rows, start=4):
        member_name = matched_by_war.get(id(war), "")
        values = [
            war.name,
            war.school,
            war.club,
            war.rank_strategy,
            war.rank_output,
            war.rank_heal,
            war.kill,
            war.assist,
            war.contribution,
            war.damage,
            war.building_damage,
            war.core_damage,
            war.heal,
            war.serious_injury,
            war.tank,
            member_name or "未匹配",
            war.source,
            war.confidence,
        ]
        _write_row(
            ws,
            index,
            values,
            number_formats={
                4: "0",
                5: "0",
                6: "0",
                7: "#,##0",
                8: "#,##0",
                9: "#,##0",
                10: "#,##0",
                11: "#,##0",
                12: "#,##0",
                13: "#,##0",
                14: "0",
                15: "#,##0",
                18: "0%",
            },
            alignments={1: _left(), 2: _center(), 3: _left(), 17: _left()},
        )
        if not member_name:
            ws.cell(index, 16).fill = _fill(COLORS["yellow"])
    if rows:
        ws.auto_filter.ref = f"A3:R{3 + len(rows)}"
        ws.freeze_panes = "B4"
        ws.conditional_formatting.add(
            f"J4:J{3 + len(rows)}",
            DataBarRule(start_type="num", start_value=0, end_type="max", color="5B9BD5"),
        )
        ws.conditional_formatting.add(
            f"M4:M{3 + len(rows)}",
            DataBarRule(start_type="num", start_value=0, end_type="max", color="70AD47"),
        )
    _auto_widths(ws, headers, 4, max(4, 3 + len(rows)))
    ws.column_dimensions["Q"].width = 36


def _build_class_summary(workbook: Workbook, analysis: Analysis) -> None:
    ws = workbook.create_sheet("职业分析")
    headers = [
        "职业",
        "名单人数",
        "出勤人数",
        "出勤率",
        "平均总战力",
        "平均对玩家伤害",
        "平均治疗",
        "平均承伤",
        "合计击败",
        "合计助攻",
    ]
    _title(
        ws,
        "职业分析",
        "出勤率基于已抓取名单；数据不完整时仅供参考。",
        len(headers),
    )
    _header_row(ws, 4, headers)
    for index, row in enumerate(analysis.class_summary, start=5):
        values = [
            row["职业"],
            row["名单人数"],
            row["参战人数"],
            row["参战率"] if row["参战率"] is not None else "—",
            row["平均总战力"] if row["平均总战力"] is not None else "—",
            row["平均对玩家伤害"] if row["平均对玩家伤害"] is not None else "—",
            row["平均治疗"] if row["平均治疗"] is not None else "—",
            row["平均承伤"] if row["平均承伤"] is not None else "—",
            row["合计击败"],
            row["合计助攻"],
        ]
        _write_row(
            ws,
            index,
            values,
            number_formats={
                2: "0",
                3: "0",
                4: "0.0%",
                5: "#,##0",
                6: "#,##0",
                7: "#,##0",
                8: "#,##0",
                9: "#,##0",
                10: "#,##0",
            },
            alignments={1: _left()},
        )
    last_row = 4 + len(analysis.class_summary)
    if analysis.class_summary:
        chart = BarChart()
        chart.type = "col"
        chart.style = 10
        chart.title = "各职业名单人数 / 出勤人数"
        chart.y_axis.title = "人数"
        chart.x_axis.title = "职业"
        data = Reference(ws, min_col=2, max_col=3, min_row=4, max_row=last_row)
        categories = Reference(ws, min_col=1, min_row=5, max_row=last_row)
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(categories)
        chart.height = 8
        chart.width = 16
        ws.add_chart(chart, f"A{last_row + 3}")
        ws.auto_filter.ref = f"A4:J{last_row}"
        ws.freeze_panes = "A5"
    _auto_widths(ws, headers, 5, max(5, last_row))


def _warning_level(text: str) -> str:
    """把抓取日志按风险分级，避免“治疗榜抓取失败”只显示成低级提示。"""
    high = ("失败", "不完整", "达到最大", "缺少", "冲突", "未识别到底部")
    medium = ("不一致", "未识别", "跳过", "补号", "未找到", "只有")
    if any(word in text for word in high):
        return "高"
    if any(word in text for word in medium):
        return "中"
    return "低"


def _build_quality(
    workbook: Workbook,
    analysis: Analysis,
    import_warnings: list[str],
    table_audits: list[dict[str, Any]],
    source_files: list[str],
) -> None:
    ws = workbook.create_sheet("数据质量")
    headers = ["级别", "问题", "说明"]
    _title(
        ws,
        "数据质量与追溯",
        "用于复核 OCR 漏识别、模糊匹配、名单缺口和战报完整性。",
        8,
    )
    _section(ws, 4, "完整性检查", 8)
    checks = [
        (
            "战报数据",
            ("完整" if not analysis.battle_assumed else "完整（人工确认）")
            if analysis.battle_complete
            else "不完整",
        ),
        (
            "成员名单",
            ("完整" if not analysis.roster_assumed else "完整（人工确认）")
            if analysis.roster_complete
            else "不完整",
        ),
        ("已导入成员", analysis.overview["名单已导入人数"]),
        ("界面显示总人数", analysis.overview["俱乐部界面总人数"] or "未识别"),
        ("已导入战报角色", analysis.overview["战报角色数"]),
        ("未匹配战报角色", analysis.overview["战报外角色数"]),
    ]
    for index, (label, value) in enumerate(checks):
        column = 1 + (index % 3) * 2
        row = 5 + (index // 3) * 2
        ws.cell(row, column, label).font = _font(size=9, color=COLORS["brown_2"])
        ws.cell(row, column).fill = _fill(COLORS["cream"])
        ws.cell(row, column).alignment = _left()
        value_cell = ws.cell(row, column + 1, value)
        value_cell.font = _font(size=10, bold=True, color=COLORS["brown"])
        value_cell.fill = _fill(COLORS["cream"])
        value_cell.alignment = _center()
        ws.cell(row, column).border = BORDER
        value_cell.border = BORDER

    section_row = 10
    _section(ws, section_row, "问题清单", 8)
    _header_row(ws, section_row + 1, headers)
    issues = list(analysis.quality_issues)
    issues.extend(
        {
            "级别": _warning_level(warning),
            "问题": "导入提示",
            "说明": warning,
        }
        for warning in import_warnings
    )
    if not issues:
        issues = [{"级别": "低", "问题": "无异常", "说明": "未发现需要人工复核的项目。"}]
    for index, issue in enumerate(issues, start=section_row + 2):
        ws.cell(index, 1, issue["级别"])
        ws.cell(index, 2, issue["问题"])
        ws.cell(index, 3, issue["说明"])
        ws.merge_cells(start_row=index, start_column=3, end_row=index, end_column=8)
        for column in range(1, 9):
            cell = ws.cell(index, column)
            cell.font = _font(size=9)
            cell.fill = _fill(COLORS["cream"] if index % 2 == 0 else COLORS["white"])
            cell.border = BORDER
            cell.alignment = _left(True) if column >= 3 else _center()
        level_color = {
            "高": (COLORS["red"], COLORS["red_text"]),
            "中": (COLORS["yellow"], COLORS["yellow_text"]),
            "低": (COLORS["green"], COLORS["green_text"]),
        }.get(issue["级别"], (COLORS["gray"], COLORS["ink"]))
        ws.cell(index, 1).fill = _fill(level_color[0])
        ws.cell(index, 1).font = _font(size=9, bold=True, color=level_color[1])
        ws.row_dimensions[index].height = 32

    audit_row = section_row + 2 + len(issues) + 2
    _section(ws, audit_row, "截图/文件读取记录", 8)
    audit_headers = ["类型", "模式", "文件", "识别行数", "声明总数", "平均置信度", "提示"]
    _header_row(ws, audit_row + 1, audit_headers)
    for index, audit in enumerate(table_audits, start=audit_row + 2):
        values = [
            audit.get("kind"),
            audit.get("mode"),
            audit.get("source"),
            audit.get("rows"),
            audit.get("declared_total"),
            audit.get("confidence"),
            audit.get("warnings"),
        ]
        _write_row(
            ws,
            index,
            values,
            number_formats={4: "0", 5: "0", 6: "0.0%"},
            alignments={3: _left(True), 7: _left(True)},
        )
    if not table_audits:
        ws.merge_cells(
            start_row=audit_row + 2,
            start_column=1,
            end_row=audit_row + 2,
            end_column=7,
        )
        cell = ws.cell(audit_row + 2, 1, "本次没有截图读取记录。")
        cell.font = _font(size=9, color=COLORS["brown_2"])
        cell.fill = _fill(COLORS["cream"])
    _set_widths(ws, {1: 12, 2: 18, 3: 46, 4: 12, 5: 12, 6: 14, 7: 48, 8: 10})


def _build_guide(workbook: Workbook, analysis: Analysis) -> None:
    ws = workbook.create_sheet("使用说明")
    _title(
        ws,
        "使用说明与口径",
        "请先阅读本页，再使用报表做分红、考勤或管理判断。",
        6,
    )
    sections = [
        (
            "推荐数据流程",
            [
                "1. 打开“成员管理 → 成员信息”，在工具中先抓取完整成员名单，并用底部总人数校验。",
                "2. 在成员核对页检查高亮姓名；生僻字、装饰符号被 OCR 认错时直接双击修改。",
                "3. 手动切到“俱乐部数据详情”，工具自动依次抓取战略、输出、治疗三组榜单。",
                "4. 只有三榜都通过排名连续与到底校验、且名单人数一致时，未命中成员才判为缺勤。",
            ],
        ),
        (
            "官方接口说明",
            [
                "目前没有面向普通玩家的、公开稳定的领地战/俱乐部成员查询 API。",
                "俱乐部领地战页面是否存在 CSV 导出尚未确认；本工具不依赖 CSV，直接读取屏幕画面。",
                "不建议依赖抓包或第三方“大神”接口：协议可能变化、可能触发风控，也涉及账号与隐私风险。",
                "如果后续官方开放接口，可替换数据采集层，不影响成员匹配、出勤判定与 Excel 输出。",
            ],
        ),
        (
            "截图要求",
            [
                "工具直接截取游戏窗口前台画面，不需要你提供截图；抓取期间请不要移动鼠标或按键。",
                "成员页与三组榜单都由工具自动回到顶部后逐屏向下滚动，按序号/排名与姓名去重。",
                "抓取结束条件同时使用“排名连续”“到底提示”“连续多次无新增行”，避免漏行。",
                "无法可靠匹配的角色统一标记为“待核对”，不会直接计入缺勤。",
            ],
        ),
        (
            "字段与评分口径",
            [
                "加入时间：优先保留游戏显示的“N天前”，并按报表日期折算加入日期；折算值可能有 1 天误差。",
                "综合评分：在当前已导入战报角色中计算百分位；输出、治疗、承伤按职业/数据自动分桶。",
                "KDA：(击败+助攻)/max(1,重伤)；每死输出：对玩家伤害/max(1,重伤)。",
                "评分是相对值，不是官方评分；不同场次、不同人数、不同目标下不宜直接跨周比较。",
            ],
        ),
        (
            "隐私与合规",
            [
                "工具默认只在本机处理截图和 CSV，不上传数据；不要把账号密码或登录 Cookie 写入配置。",
                "请仅处理你有权管理的俱乐部成员数据，并对成员隐私和内部排名做好权限控制。",
            ],
        ),
    ]
    row = 4
    for heading, items in sections:
        _section(ws, row, heading, 6)
        row += 1
        for item in items:
            ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
            cell = ws.cell(row, 1, f"• {item}")
            cell.font = _font(size=9, color=COLORS["brown_2"])
            cell.fill = _fill(COLORS["cream"] if row % 2 == 0 else COLORS["white"])
            cell.alignment = _left(True)
            cell.border = BORDER
            ws.row_dimensions[row].height = 28
            row += 1
        row += 1
    _set_widths(ws, {1: 26, 2: 26, 3: 26, 4: 26, 5: 26, 6: 26})


def _safe_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def summarize_import_audits(tables: list[Any]) -> list[dict[str, Any]]:
    result = []
    for table in tables:
        result.append(
            {
                "kind": table.kind,
                "mode": table.mode,
                "source": table.source,
                "rows": len(table.rows),
                "declared_total": table.declared_total,
                "confidence": table.confidence,
                "warnings": "；".join(table.warnings),
            }
        )
    return result
