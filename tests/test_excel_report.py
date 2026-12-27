from openpyxl import load_workbook

from nsh_tool.analysis import build_analysis
from nsh_tool.excel_report import build_excel
from nsh_tool.models import Member, WarRow


def test_excel_contains_all_core_sheets(tmp_path):
    analysis = build_analysis(
        [
            Member(
                name="忘忧啊",
                school="九灵",
                power=200000,
                joined_raw="700天前",
                joined_days=700,
            ),
            Member(
                name="如影随形",
                school="铁衣",
                power=190000,
                joined_raw="732天前",
                joined_days=732,
            ),
        ],
        [
            WarRow(
                name="忘忧啊",
                school="九灵",
                club="示例俱乐部",
                kill=17,
                assist=81,
                contribution=477,
                damage=3943195,
                building_damage=0,
                core_damage=0,
                heal=0,
                serious_injury=1,
                tank=1200000,
            )
        ],
        club="示例俱乐部",
        week="测试周",
        report_date="2026-12-26",
        battle_complete=True,
        roster_complete=True,
    )
    output = tmp_path / "report.xlsx"
    build_excel(analysis, output)
    workbook = load_workbook(output, read_only=True)
    assert workbook.sheetnames == [
        "总览",
        "成员对比",
        "出勤排名",
        "缺勤名单",
        "待确认名单",
        "战报明细",
        "职业分析",
        "数据质量",
        "使用说明",
    ]
    assert workbook["成员对比"]["B4"].value == "忘忧啊"
    assert workbook["成员对比"]["K5"].value == "缺勤"
    headers = [cell.value for cell in workbook["成员对比"][3]]
    assert len(headers) == 33
    assert headers[10] == "出勤判定"
    assert headers[11] == "命中榜单"
    workbook.close()


def test_absent_sheet_explains_incomplete_roster(tmp_path):
    analysis = build_analysis(
        [Member(name="甲", confidence=0.99)],
        [],
        battle_complete=True,
        roster_complete=False,
    )
    output = tmp_path / "report.xlsx"
    build_excel(analysis, output)
    workbook = load_workbook(output, read_only=True)
    text = workbook["缺勤名单"]["A5"].value
    assert "成员名单未抓全" in text
    # 总览“缺勤”卡片不能显示 0，否则会被理解成全员出勤
    assert workbook["总览"]["J6"].value == "待补齐数据"
    workbook.close()
