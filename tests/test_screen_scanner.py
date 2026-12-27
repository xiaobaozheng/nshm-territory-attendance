import pytest

from pathlib import Path

from nsh_tool.models import Member, ParsedTable
from nsh_tool.screen_scanner import (
    BattleScan,
    CapturedFrame,
    LiveScanner,
    ScreenSession,
    _record_field_votes,
    _resolve_field_votes,
    _fixed_panel_y,
    _frame_pairs,
    battle_override_blockers,
)


class _DummyScanner:
    pass


def _table(rows, tokens) -> ParsedTable:
    return ParsedTable(
        kind="battle",
        rows=rows,
        source="frame.png",
        mode="strategy",
        raw_text=tokens,
    )


def _token(text, y, height=20):
    return {"text": text, "y": y, "height": height, "x": 0, "width": 100}


def test_bottom_marker_ignores_player_name_near_top():
    table = _table(
        [{"name": "Endless"}],
        [_token("Endless", 100), _token("俱乐部", 120)],
    )
    assert LiveScanner._has_bottom_marker(_DummyScanner(), table) is False


def test_bottom_marker_requires_footer_below_last_row():
    table = _table(
        [{"name": "甲"}],
        [_token("甲", 820), _token("已经到底了", 900), _token("页脚", 940)],
    )
    assert LiveScanner._has_bottom_marker(_DummyScanner(), table) is True


def test_no_data_marker():
    table = _table([], [_token("暂无数据", 500)])
    assert LiveScanner._has_no_data_marker(_DummyScanner(), table) is True


def test_bottom_marker_ignores_player_named_daodi():
    table = _table(
        [{"name": "到底"}],
        [
            {"text": "到底", "y": 900, "height": 20, "x": 1200, "width": 100},
            {"text": "页脚", "y": 940, "height": 20, "x": 1200, "width": 100},
        ],
    )
    assert LiveScanner._has_bottom_marker(_DummyScanner(), table, 2560, 1000) is False


def test_bottom_marker_ignores_left_side_chat_text():
    tokens = [{"text": "没有更多消息", "y": 900, "height": 20, "x": 40, "width": 160}]
    table = _table([], tokens)
    assert LiveScanner._has_bottom_marker(_DummyScanner(), table, 2560, 1000) is False


def test_counts_valid_rejects_impossible_footer():
    assert LiveScanner._counts_valid(32, 90, 90) is True
    assert LiveScanner._counts_valid(None, 90, 90) is True
    # 90 被误读成 9（小于在线人数）时不能作为总人数
    assert LiveScanner._counts_valid(32, 9, 90) is False
    assert LiveScanner._counts_valid(50, 45, 40) is False
    assert LiveScanner._counts_valid(0, 0, 0) is False


def test_declared_total_requires_three_consistent_votes():
    # 单帧误读成 45 不能提前结束
    assert LiveScanner._stable_declared([45, 90, 90], 32, 90) is None
    assert LiveScanner._stable_declared([90, 90, 90], 32, 90) == 90
    # 90 误读成 9（小于在线人数 32）即使连续三帧也不接受
    assert LiveScanner._stable_declared([9, 9, 9], 32, 90) is None
    assert LiveScanner._stable_declared([90, 90], 32, 90) is None


def test_override_blockers_exclude_failed_modes():
    scan = BattleScan(
        war_rows=[],
        tables=[],
        mode_counts={"strategy": 10, "healing": 3},
        complete=False,
        mode_complete={"strategy": False, "healing": False},
        mode_failed={"output": True},
    )
    assert battle_override_blockers(scan) == ["output"]


def _battle_row(rank, name, y):
    return {"rank": rank, "name": name, "y": y}


def test_frame_pairs_drops_bottom_self_row():
    # 页面底部固定的“本人排名”栏（51）不能当成榜内第 8 行
    table = _table(
        [
            _battle_row(1, "忘忧啊", 448),
            _battle_row(2, "百里嫣", 538),
            _battle_row(51, "安多尼拉鸡", 1104),
        ],
        [],
    )
    pairs = _frame_pairs(table, 1104.0)
    assert [rank for rank, _ in pairs] == [1, 2]


def test_frame_pairs_drops_backward_and_duplicate_ranks():
    # 滚动动画途中会出现往回跳的行，必须丢掉，否则后一行会覆盖正确姓名
    table = _table(
        [
            _battle_row(17, "林哥哥", 448),
            _battle_row(8, "渡寒芜", 538),
            _battle_row(18, "如影随形", 628),
            _battle_row(18, "重复", 718),
        ],
        [],
    )
    pairs = _frame_pairs(table, None)
    assert [rank for rank, _ in pairs] == [17, 18]
    assert pairs[1][1]["name"] == "如影随形"


def test_frame_pairs_skips_rows_without_rank():
    table = _table(
        [
            _battle_row(None, "72791", 448),
            {"rank": 3, "name": "你", "y": 538, "rank_inferred": True},
            _battle_row(4, "执鼎", 628),
        ],
        [],
    )
    assert [rank for rank, _ in _frame_pairs(table, None)] == [4]


def test_fixed_panel_y_finds_repeated_bottom_row():
    def tokens(y):
        return [
            {"text": "排名", "y": 330, "height": 20, "x": 160, "width": 100},
            {"text": "安多尼拉鸡", "y": y, "height": 20, "x": 600, "width": 100},
            {"text": "页脚", "y": 1370, "height": 14, "x": 600, "width": 80},
        ]

    tables = [_table([], tokens(1100 + index % 3)) for index in range(10)]
    # 取的是文本行中心（y + height/2），允许 ±2 像素抖动
    assert _fixed_panel_y(tables) == pytest.approx(1111, abs=2)


def test_fixed_panel_y_needs_enough_frames():
    tables = [_table([], [{"text": "安多尼拉鸡", "y": 1100, "height": 20}])]
    assert _fixed_panel_y(tables) is None


def _member(**kwargs) -> Member:
    return Member(name="青橘", **kwargs)


def test_field_votes_take_majority_reading():
    # 同一行会被相邻两帧各拍一次，多帧一致的读数优先。
    target = _member(power=199528, school="九灵")
    _record_field_votes(target, _member(power=199528, school="九灵"))
    _record_field_votes(target, _member(power=201706, school="鸿音"))
    _record_field_votes(target, _member(power=201706, school="九灵"))
    _record_field_votes(target, _member(power=201706, school="九灵"))
    _resolve_field_votes(target)
    assert target.power == 201706
    assert target.school == "九灵"
    assert "field_conflicts" not in target.raw


def test_field_votes_flag_tie_for_review():
    target = _member(power=199528, school="九灵")
    _record_field_votes(target, _member(power=199528, school="九灵"))
    _record_field_votes(target, _member(power=201706, school="九灵"))
    _resolve_field_votes(target)
    # 打平时保留先读到的值，但要留下冲突标记让人工核对。
    assert target.power == 199528
    assert target.raw["field_conflicts"] == ["power"]


def test_capture_reuses_frame_when_screen_is_the_same():
    """滚到底后连拍的同一屏：复用上一帧，不再落盘、不再 OCR。"""
    session = object.__new__(ScreenSession)
    session._last_thumb = None
    session._last_frame = None
    session.reused_frames = 0
    frame = CapturedFrame(
        image=None, source=Path("frame_001.png"), origin_x=0, origin_y=0
    )
    same = np.full((36, 64), 128, dtype=np.int16)
    assert session._reusable_frame(same) is None

    session._last_thumb = same
    session._last_frame = frame
    # 只差一点点（鼠标光标、界面动画）仍算同一屏
    noisy = same.copy()
    noisy[0:2, 0:4] = 200
    assert session._reusable_frame(noisy) is frame
    assert session.reused_frames == 1
    # 真翻页了就不能复用
    moved = same.copy()
    moved[10:20, :] = 0
    assert session._reusable_frame(moved) is None


def test_screen_thumb_is_small_and_stable():
    from PIL import Image

    thumb = ScreenSession._screen_thumb(Image.new("RGB", (2560, 1440), "white"))
    assert thumb.shape == (36, 64)

import numpy as np
