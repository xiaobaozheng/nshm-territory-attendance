from nsh_tool.analysis import build_analysis
from nsh_tool.live_pipeline import export_live_csvs, run_live_build
from nsh_tool.models import Member, WarRow
from nsh_tool.ocr_tables import OcrToken, _member_counts
from nsh_tool.screen_scanner import BattleScan, MemberScan, _merge_war


def _token(text: str) -> OcrToken:
    return OcrToken(text=text, score=0.9, x=0, y=0, width=10, height=10)


def test_member_footer_counts_online_total_capacity():
    online, total, capacity = _member_counts(
        [_token("成员："), _token("32/90/90")]
    )
    assert (online, total, capacity) == (32, 90, 90)


def test_member_footer_counts_split_numbers():
    online, total, capacity = _member_counts(
        [_token("成员：32/"), _token("90"), _token("/"), _token("90")]
    )
    assert (online, total, capacity) == (32, 90, 90)


def test_attendance_boards_and_absent():
    members = [Member(name="甲", confidence=0.99), Member(name="乙", confidence=0.99)]
    war_rows = [WarRow(name="甲", rank_strategy=1, rank_output=4)]
    analysis = build_analysis(
        members,
        war_rows,
        battle_complete=True,
        roster_complete=True,
        full_attendance_scan=True,
    )
    by_name = {item.member.name: item for item in analysis.compared}
    assert by_name["甲"].attendance == "已出勤"
    assert by_name["甲"].boards == ["战略", "输出"]
    assert by_name["乙"].attendance == "缺勤"
    assert analysis.overview["已出勤人数"] == 1
    assert analysis.overview["缺勤人数"] == 1


def test_incomplete_scan_never_marks_absent():
    analysis = build_analysis(
        [Member(name="甲", confidence=0.9)],
        [],
        battle_complete=False,
        roster_complete=False,
        full_attendance_scan=True,
    )
    assert analysis.compared[0].attendance == "待核对"
    assert analysis.overview["缺勤人数"] == 0


def test_incomplete_roster_never_marks_absent():
    analysis = build_analysis(
        [Member(name="甲", confidence=0.99)],
        [],
        battle_complete=True,
        roster_complete=False,
        full_attendance_scan=True,
    )
    assert analysis.compared[0].attendance == "待核对"
    assert analysis.overview["缺勤人数"] == 0


def test_low_confidence_absent_member_is_pending():
    analysis = build_analysis(
        [Member(name="甲", confidence=0.3)],
        [],
        battle_complete=True,
        roster_complete=True,
        full_attendance_scan=True,
    )
    assert analysis.compared[0].attendance == "待核对"


def test_duplicate_member_names_are_pending_and_not_double_counted():
    analysis = build_analysis(
        [Member(name="小云", confidence=0.99), Member(name="小云", confidence=0.99)],
        [WarRow(name="小云", rank_strategy=1, kill=9)],
        battle_complete=True,
        roster_complete=True,
        full_attendance_scan=True,
    )
    assert [item.attendance for item in analysis.compared] == ["待核对", "待核对"]
    assert analysis.overview["已出勤人数"] == 0


def test_two_war_rows_for_same_member_are_merged():
    analysis = build_analysis(
        [Member(name="如影随形", confidence=0.99)],
        [
            WarRow(name="如影随形", rank_strategy=2, kill=9),
            WarRow(name="如影随形", rank_heal=7, tank=2379506),
        ],
        battle_complete=True,
        roster_complete=True,
        full_attendance_scan=True,
    )
    war = analysis.compared[0].war
    assert war is not None
    assert (war.rank_strategy, war.rank_heal) == (2, 7)
    assert war.kill == 9
    assert war.tank == 2379506
    assert analysis.overview["总击败"] == 9


def test_merge_war_keeps_zero_values():
    target = WarRow(name="甲", heal=0)
    source = WarRow(name="甲", heal=100, serious_injury=0)
    _merge_war(target, source)
    assert target.heal == 0
    assert target.serious_injury == 0


def test_live_csv_exports_are_prefixed_and_utf8_bom(tmp_path):
    analysis = build_analysis(
        [Member(name="甲", school="素问", power=100, confidence=0.99)],
        [WarRow(name="甲", rank_strategy=1, kill=1)],
        battle_complete=True,
        roster_complete=True,
        full_attendance_scan=True,
    )
    paths = export_live_csvs(
        analysis,
        tmp_path,
        prefix="上期",
        member_tables=[],
        battle_tables=[],
    )
    assert [path.name for path in paths] == [
        "上期_成员名单.csv",
        "上期_战报原始数据.csv",
        "上期_出勤对比.csv",
    ]
    assert paths[2].read_bytes().startswith(b"\xef\xbb\xbf")
    header = paths[2].read_text(encoding="utf-8-sig").splitlines()[0]
    assert "服务器" in header and "对建筑伤害" in header and "综合评分" in header


def test_battle_raw_csv_deduplicates_same_rank(tmp_path):
    analysis = build_analysis(
        [Member(name="甲", confidence=0.99)],
        [WarRow(name="甲", rank_strategy=1, kill=1)],
        battle_complete=True,
        roster_complete=True,
        full_attendance_scan=True,
    )

    class FakeTable:
        mode = "strategy"
        source = "run/frame_001.png"
        rows = [
            {"rank": 1, "name": "甲", "kill": 1, "confidence": 0.8},
            {"rank": 1, "name": "甲", "kill": 1, "confidence": 0.9},
        ]

    paths = export_live_csvs(
        analysis,
        tmp_path,
        prefix="上期",
        member_tables=[],
        battle_tables=[FakeTable()],
    )
    lines = paths[1].read_text(encoding="utf-8-sig").splitlines()
    assert len(lines) == 2
    assert lines[1].endswith(",2")


def test_short_name_one_char_diff_is_not_fuzzy_matched():
    analysis = build_analysis(
        [Member(name="夜雨声烦", confidence=0.99), Member(name="夜雨声烦啊", confidence=0.99)],
        [
            WarRow(name="夜雨声烦啊", rank_strategy=1),
            WarRow(name="夜雨声烦呀", rank_strategy=2),
        ],
        battle_complete=True,
        roster_complete=True,
        full_attendance_scan=True,
    )
    by_name = {item.member.name: item for item in analysis.compared}
    assert by_name["夜雨声烦啊"].attendance == "已出勤"
    assert by_name["夜雨声烦啊"].match_type == "exact"
    assert by_name["夜雨声烦"].attendance == "缺勤"


def test_exact_match_is_not_stolen_by_similar_row():
    analysis = build_analysis(
        [Member(name="安多尼拉鸡", confidence=0.99)],
        [
            WarRow(name="安多尼拉鸡", rank_heal=3, tank=100),
            WarRow(name="安多尼拉鸡腿", rank_heal=9, tank=999),
        ],
        battle_complete=True,
        roster_complete=True,
        full_attendance_scan=True,
    )
    by_name = {item.member.name: item for item in analysis.compared}
    assert by_name["安多尼拉鸡"].attendance == "已出勤"
    assert by_name["安多尼拉鸡"].match_type == "exact"
    assert by_name["安多尼拉鸡"].war.tank == 100
    assert [row.name for row in analysis.unmatched_war] == ["安多尼拉鸡腿"]


def test_missing_serious_injury_does_not_fake_survival():
    analysis = build_analysis(
        [Member(name="甲", confidence=0.99), Member(name="乙", confidence=0.99)],
        [
            WarRow(name="甲", rank_strategy=1, damage=1000, serious_injury=None),
            WarRow(name="乙", rank_strategy=2, damage=1000, serious_injury=20),
        ],
        battle_complete=True,
        roster_complete=True,
        full_attendance_scan=True,
    )
    by_name = {item.member.name: item for item in analysis.compared}
    assert by_name["甲"].survival is None
    assert by_name["甲"].kda is None
    assert by_name["甲"].per_death_damage is None
    assert by_name["乙"].survival is not None


def test_manual_assumed_complete_is_labelled(tmp_path):
    member_scan = MemberScan(
        members=[Member(name="甲", confidence=0.99)],
        tables=[],
        online_count=32,
        declared_total=90,
        capacity=90,
        complete=False,
        assumed_complete=True,
    )
    battle_scan = BattleScan(
        war_rows=[WarRow(name="丙", rank_strategy=1)],
        tables=[],
        mode_counts={"strategy": 1},
        complete=False,
        mode_complete={"strategy": False},
        mode_failed={"output": True},
        assumed_complete=True,
    )
    result = run_live_build(
        member_scan,
        battle_scan,
        output=tmp_path / "report.xlsx",
        club="示例俱乐部",
        week="测试周",
        report_date="2026-12-26",
    )
    analysis = result.analysis
    assert analysis.roster_complete and analysis.roster_assumed
    assert analysis.battle_complete and analysis.battle_assumed
    assert any("人工确认" in issue["问题"] for issue in analysis.quality_issues)
    assert analysis.compared[0].attendance == "缺勤"
