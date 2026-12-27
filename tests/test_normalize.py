from nsh_tool.normalize import fuzzy_score, match_key, parse_days_ago, parse_int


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
