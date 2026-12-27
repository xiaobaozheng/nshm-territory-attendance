from nsh_tool.ocr_tables import (
    BATTLE_BASE_COLUMNS,
    _header_matches,
    _repair_rank_sequences,
)


def test_header_matches_is_not_substring():
    # “对玩家伤害”里含“玩家”，但它是伤害列，不是角色列
    assert _header_matches("对玩家伤害化", ("对玩家伤害", "人伤"))
    assert not _header_matches("对玩家伤害化", BATTLE_BASE_COLUMNS["name"])
    assert _header_matches("角色", BATTLE_BASE_COLUMNS["name"])
    assert _header_matches("玩家", BATTLE_BASE_COLUMNS["name"])


def test_header_matches_allows_sort_noise_and_truncation():
    assert _header_matches("总战力八", ("总战力", "战力"))
    assert _header_matches("总贡献度", ("总贡献", "贡献"))
    # 少读一个字还能认，但不能只凭一个字就命中
    assert _header_matches("上次在", ("上次在线",))
    assert not _header_matches("角", ("角色",))


def test_repair_rank_sequences_keeps_bottom_self_row():
    # 底部“本人排名”是 51，不能被相邻的 69 硬改成 70
    rows = [{"rank": 68}, {"rank": 69}, {"rank": 51}]
    assert _repair_rank_sequences(rows) == 0
    assert [row["rank"] for row in rows] == [68, 69, 51]


def test_repair_rank_sequences_fixes_confirmed_misread():
    # 24 被读成 10，下一行 26 能确认这里应该是 25
    rows = [{"rank": 24}, {"rank": 10}, {"rank": 26}]
    assert _repair_rank_sequences(rows) == 1
    assert [row["rank"] for row in rows] == [24, 25, 26]


def test_repair_rank_sequences_keeps_ties():
    rows = [{"rank": 5}, {"rank": 6}, {"rank": 6}]
    assert _repair_rank_sequences(rows) == 0


def test_run_ocr_reuses_cached_tokens(tmp_path, monkeypatch):
    """同一张图（滚到底后的重复帧）第二次直接读缓存，不再跑模型。"""
    from PIL import Image

    from nsh_tool import ocr_tables

    image = tmp_path / "frame_001.png"
    Image.new("RGB", (8, 8), "white").save(image)
    calls: list[int] = []

    class _Output:
        boxes = [[[0, 0], [10, 0], [10, 10], [0, 10]]]
        txts = ["测试"]
        scores = [0.99]

    class _Engine:
        def __call__(self, pixels):
            calls.append(1)
            return _Output()

    monkeypatch.setattr(ocr_tables, "get_v6_engine", lambda: _Engine())
    monkeypatch.setattr(ocr_tables, "OCR_CACHE_HITS", 0)
    cache = tmp_path / "cache"

    first = ocr_tables.run_ocr(image, cache)
    second = ocr_tables.run_ocr(image, cache)

    assert len(calls) == 1
    assert [token.text for token in first] == [token.text for token in second]
    assert ocr_tables.OCR_CACHE_HITS == 1
