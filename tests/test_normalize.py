from nsh_tool.normalize import (
    fuzzy_score,
    match_key,
    normalize_school,
    parse_days_ago,
    parse_int,
)


def test_match_key_ignores_decorations_and_spacing():
    assert match_key("✨ 林哥哥") == "林哥哥"
    assert match_key("玩家甲丶") == "玩家甲"
    assert match_key("ＡＢＣ １２") == "abc12"


def test_parse_numbers():
    assert parse_int(" 17/2") == 17
    assert parse_int("5,192,053") == 5192053
    assert parse_int("O") is None
    assert parse_int("1O") == 10
    assert parse_days_ago("741天前") == 741


def test_fuzzy_score():
    assert fuzzy_score("青衫", "青衫客") > 0.7


def test_normalize_school_strips_prefix_noise():
    # 职业列紧挨等级和认证图标，裁切框常把残字一起读进来。
    assert normalize_school("九灵") == "九灵"
    assert normalize_school("遵九灵") == "九灵"
    assert normalize_school("永鸿音") == "鸿音"
    assert normalize_school("58 铁衣") == "铁衣"
    assert normalize_school("29 铁衣") == "铁衣"
    # 认不出来的保持原样，不要硬猜。
    assert normalize_school("某某门") == "某某门"
