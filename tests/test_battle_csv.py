from pathlib import Path

from nsh_tool.battle_csv import parse_battle_csv, parse_battle_csv_details


def test_parse_native_sectioned_csv(tmp_path: Path):
    path = tmp_path / "battle.csv"
    path.write_text(
        '"示例俱乐部","2"\n'
        '"玩家名字","职业","击败/清泉","助攻","资源","对玩家伤害","对建筑伤害","治疗值","承受伤害","重伤","复活/清泉","焚骨"\n'
        '"忘忧啊","九灵"," 17/2","81","10","3943195","0","0","1200000","1","3","0"\n'
        '"小猫仆","素问","0/0","50","4","1000","0","1313211","2445808","2","8","0"\n',
        encoding="utf-8-sig",
    )
    rows, warnings = parse_battle_csv(path)
    assert warnings == []
    assert [row.name for row in rows] == ["忘忧啊", "小猫仆"]
    assert rows[0].kill == 17
    assert rows[0].damage == 3943195
    assert rows[1].heal == 1313211
    assert all(row.club == "示例俱乐部" for row in rows)
    details = parse_battle_csv_details(path)
    assert details.complete is True


def test_filter_target_club(tmp_path: Path):
    path = tmp_path / "battle.csv"
    path.write_text(
        '"甲","1"\n"玩家名字","职业","击败/清泉"\n"甲玩家","铁衣","1/0"\n\n'
        '"乙","1"\n"玩家名字","职业","击败/清泉"\n"乙玩家","素问","0/0"\n',
        encoding="utf-8",
    )
    rows, warnings = parse_battle_csv(path, target_club="乙")
    assert warnings == []
    assert [row.name for row in rows] == ["乙玩家"]


def test_detect_truncated_native_export(tmp_path: Path):
    path = tmp_path / "partial.csv"
    path.write_text(
        '"示例俱乐部","45"\n'
        '"玩家名字","职业","击败/清泉"\n'
        '"甲","铁衣","1/0"\n'
        '"乙","素问","0/0"\n',
        encoding="utf-8",
    )
    details = parse_battle_csv_details(path)
    assert details.complete is False
    assert details.declared_total == 45
    assert any("导出不完整" in warning for warning in details.warnings)


def test_single_table_without_section_header_is_incomplete(tmp_path: Path):
    path = tmp_path / "single.csv"
    path.write_text(
        "玩家名字,职业,击败\n甲,九灵,1\n乙,素问,2\n", encoding="utf-8"
    )
    details = parse_battle_csv_details(path)
    assert details.complete is False
    assert any("段头" in warning for warning in details.warnings)


def test_single_table_without_club_column_keeps_rows(tmp_path: Path):
    path = tmp_path / "single.csv"
    path.write_text(
        "玩家名字,职业,击败\n甲,九灵,1\n乙,素问,2\n", encoding="utf-8"
    )
    rows, _ = parse_battle_csv(path, target_club="示例俱乐部")
    assert [row.name for row in rows] == ["甲", "乙"]
