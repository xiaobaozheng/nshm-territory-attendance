from nsh_tool.analysis import build_analysis
from nsh_tool.models import Member, WarRow


def test_matching_and_absent_with_complete_data():
    members = [
        Member(name="忘忧啊", school="九灵", power=200000),
        Member(name="如影随形", school="铁衣", power=190000),
    ]
    war_rows = [
        WarRow(
            name="忘忧啊",
            school="九灵",
            club="示例俱乐部",
            kill=17,
            assist=81,
            contribution=477,
            damage=3943195,
        )
    ]
    result = build_analysis(
        members,
        war_rows,
        club="示例俱乐部",
        week="示例周",
        battle_complete=True,
        roster_complete=True,
    )
    assert result.overview["已匹配参战人数"] == 1
    assert result.overview["已确认未参战人数"] == 1
    assert result.compared[0].status == "已参战"
    assert result.compared[1].status == "未参战"


def test_incomplete_battle_never_marks_absent():
    result = build_analysis(
        [Member(name="甲")],
        [],
        battle_complete=False,
        roster_complete=False,
    )
    assert result.compared[0].status.startswith("待确认")
    assert result.overview["已确认未参战人数"] == 0


def test_alias_matching():
    result = build_analysis(
        [Member(name="玩家甲丶")],
        [WarRow(name="玩家甲", club="示例俱乐部", tank=100)],
        aliases={"玩家甲": "玩家甲丶"},
        battle_complete=True,
        roster_complete=True,
    )
    assert result.compared[0].status == "已参战"


def test_low_confidence_absent_can_be_confirmed():
    """名单姓名置信度偏低、三榜又没出现时先判待核对；勾选“姓名无误”后应判缺勤。"""
    member = Member(name="冬隅", school="潮光", power=180000)
    member.confidence = 0.90  # 明显低于名单整体水平，会被标成“置信度偏低”
    steady = Member(name="忘忧啊", school="九灵", power=200000)
    steady.confidence = 0.99
    members = [member, steady]
    war_rows = [WarRow(name="忘忧啊", club="示例俱乐部", kill=10)]

    result = build_analysis(
        members,
        war_rows,
        battle_complete=True,
        roster_complete=True,
    )
    item = next(entry for entry in result.compared if entry.member.name == "冬隅")
    assert item.attendance == "待核对"

    member.raw["attendance_confirmed"] = True
    result = build_analysis(
        members,
        war_rows,
        battle_complete=True,
        roster_complete=True,
    )
    item = next(entry for entry in result.compared if entry.member.name == "冬隅")
    assert item.attendance == "缺勤"
