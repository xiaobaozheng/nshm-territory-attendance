from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .models import WarRow
from .normalize import clean_text, display_name, normalize_school, parse_int


FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("玩家名字", "角色名", "玩家名", "昵称", "成员", "名字", "姓名", "角色"),
    "school": ("职业", "门派", "流派", "心法", "宗派"),
    "club": ("俱乐部", "帮会", "帮派", "公会", "势力", "所属帮会", "帮派名"),
    "kill": ("击败/清泉", "击败", "击杀", "杀敌"),
    "assist": ("助攻", "助攻数", "救援"),
    "contribution": ("总贡献", "贡献", "贡献值", "积分", "战功", "得分"),
    "damage": ("对玩家伤害", "人伤", "人伤害", "对人伤害", "总伤害", "造成伤害"),
    "armor_break": ("人伤卸甲", "对人卸甲"),
    "building_damage": ("对建筑伤害", "塔伤", "塔伤害", "对塔伤害", "建筑伤害", "拆塔"),
    "tower_break": ("破塔卸甲", "对建筑卸甲"),
    "core_damage": ("摧毁核心", "核心伤害", "摧毁建筑核心"),
    "heal": ("治疗值", "治疗", "治疗量", "奶量", "治疗输出"),
    "serious_injury": ("重伤", "重伤次数", "死亡", "死亡数", "阵亡"),
    "tank": ("承受伤害", "承伤", "受到伤害", "承伤害"),
    "revive": ("复活/清泉", "复活", "救援次数"),
    "resource": ("资源", "资源值"),
    "fire_bone": ("焚骨",),
}

_NUMERIC_FIELDS = {
    "kill",
    "assist",
    "contribution",
    "damage",
    "armor_break",
    "building_damage",
    "tower_break",
    "core_damage",
    "heal",
    "serious_injury",
    "tank",
    "revive",
    "resource",
    "fire_bone",
}


@dataclass
class BattleCsvResult:
    rows: list[WarRow] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    declared_total: int | None = None
    complete: bool = False


def _decode_bytes(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\ufffd" not in text:
            return text
    return data.decode("utf-8", errors="replace")


def _read_csv_rows(path: Path) -> list[list[str]]:
    text = _decode_bytes(path.read_bytes())
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    return [[clean_text(cell) for cell in row] for row in reader]


def _is_number_like(value: str) -> bool:
    return bool(parse_int(value) is not None and str(parse_int(value)) == value.strip())


def _find_header_map(headers: Iterable[str]) -> dict[str, int]:
    cleaned = [clean_text(h).replace("！", "").replace("!", "") for h in headers]
    result: dict[str, int] = {}
    for field, aliases in FIELD_ALIASES.items():
        for index, header in enumerate(cleaned):
            if any(header == alias or alias in header for alias in aliases):
                result[field] = index
                break
    return result


def parse_battle_csv_details(
    path: Path,
    target_club: str = "",
) -> BattleCsvResult:
    """解析原生战报 CSV，自动处理多帮会分段和普通单表。"""
    rows = [row for row in _read_csv_rows(path) if any(cell != "" for cell in row)]
    warnings: list[str] = []
    if not rows:
        return BattleCsvResult(warnings=[f"{path.name}: 文件为空"])

    section_indexes: list[int] = []
    for index, row in enumerate(rows):
        non_empty = [cell for cell in row if cell != ""]
        if (
            len(non_empty) == 2
            and _is_number_like(non_empty[1])
            and not _is_number_like(non_empty[0])
            and index + 1 < len(rows)
            and len([cell for cell in rows[index + 1] if cell != ""]) >= 3
        ):
            section_indexes.append(index)

    parsed: list[WarRow] = []
    declared_counts: list[tuple[int, int]] = []
    if section_indexes:
        for section_number, start in enumerate(section_indexes):
            club_name = rows[start][0]
            if target_club and display_name(club_name) != display_name(target_club):
                continue
            declared_total = parse_int(rows[start][1])
            header_index = start + 1
            end = section_indexes[section_number + 1] if section_number + 1 < len(section_indexes) else len(rows)
            header_map = _find_header_map(rows[header_index])
            if "name" not in header_map:
                warnings.append(f"{path.name}: 帮会 {club_name} 的段头后未识别到玩家名列")
                continue
            section_rows = 0
            for row in rows[header_index + 1 : end]:
                if not row or not row[header_map["name"]]:
                    continue
                parsed.append(_row_from_values(row, header_map, club_name, f"{path.name}:{club_name}"))
                section_rows += 1
            if declared_total is not None:
                declared_counts.append((section_rows, declared_total))
        declared_total = sum(item[1] for item in declared_counts) if declared_counts else None
        complete = bool(declared_counts) and all(
            actual >= expected for actual, expected in declared_counts
        )
    else:
        header_map = _find_header_map(rows[0])
        if "name" not in header_map:
            return BattleCsvResult(
                warnings=[f"{path.name}: 未识别到玩家名列，请确认这是战报 CSV"]
            )
        for row in rows[1:]:
            if not row or not row[header_map["name"]]:
                continue
            club_index = header_map.get("club")
            club = row[club_index] if club_index is not None and club_index < len(row) else ""
            # 文件没有俱乐部列时不能整表过滤掉，否则会误报“没有战报角色”。
            if target_club and club and display_name(club) != display_name(target_club):
                continue
            parsed.append(_row_from_values(row, header_map, club, path.name))
        declared_total = None
        # 没有“帮会名,人数”段头就无法校验行数，默认按不完整处理，避免截断文件被判缺勤。
        complete = False
        if parsed:
            warnings.append(
                f"{path.name}: 未找到“帮会名,人数”校验段头，无法确认战报是否导出完整，"
                "已按不完整处理。"
            )

    if not parsed:
        suffix = f"（目标俱乐部：{target_club}）" if target_club else ""
        warnings.append(f"{path.name}: 没有解析出玩家数据{suffix}")
    if declared_counts and not complete:
        actual = sum(item[0] for item in declared_counts)
        expected = sum(item[1] for item in declared_counts)
        warnings.append(
            f"{path.name}: 战报实际只有 {actual} 行，段头声明 {expected} 人，"
            "可能是导出不完整或文件名/目标俱乐部不匹配。"
        )
    return BattleCsvResult(
        rows=parsed,
        warnings=warnings,
        declared_total=declared_total,
        complete=complete,
    )


def parse_battle_csv(
    path: Path,
    target_club: str = "",
) -> tuple[list[WarRow], list[str]]:
    result = parse_battle_csv_details(path, target_club=target_club)
    return result.rows, result.warnings


def _row_from_values(
    row: list[str],
    header_map: dict[str, int],
    club: str,
    source: str,
) -> WarRow:
    def get(field: str) -> str:
        index = header_map.get(field)
        return row[index] if index is not None and index < len(row) else ""

    values: dict[str, object] = {}
    for field in _NUMERIC_FIELDS:
        values[field] = parse_int(get(field))
    return WarRow(
        name=display_name(get("name")),
        school=normalize_school(get("school")),
        club=display_name(club),
        source=source,
        raw={"cells": row, "headers": header_map},
        **values,
    )
