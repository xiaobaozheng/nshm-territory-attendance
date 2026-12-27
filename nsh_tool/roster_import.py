from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .models import Member
from .normalize import (
    clean_text,
    display_name,
    is_missing,
    match_key,
    normalize_school,
    parse_days_ago,
    parse_int,
)


ROSTER_ALIASES = {
    "seq": ("序号", "编号", "排名"),
    "name": ("成员", "角色名", "玩家名字", "玩家名", "昵称", "姓名"),
    "server": ("服务器名", "服务器", "区服", "服"),
    "role": ("职位", "职务", "帮会职位"),
    "certified": ("认证选手", "认证"),
    "level": ("等级", "级别"),
    "school": ("职业", "流派", "门派", "心法"),
    "power": ("总战力", "战力", "评分"),
    "joined": ("加入时间", "入帮时间", "加入"),
    "online": ("上次在线", "最近在线", "在线"),
}


def _header_map(headers: list[str]) -> dict[str, int]:
    result: dict[str, int] = {}
    for field, aliases in ROSTER_ALIASES.items():
        for index, header in enumerate(headers):
            normalized = clean_text(header).replace("！", "").replace("!", "")
            if any(alias == normalized or alias in normalized for alias in aliases):
                result[field] = index
                break
    return result


def _decode(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\ufffd" not in text:
            return text
    return data.decode("utf-8", errors="replace")


def import_roster_file(path: Path) -> list[Member]:
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        workbook = load_workbook(path, read_only=True, data_only=True)
        sheet = workbook.active
        rows = [
            [clean_text(cell) for cell in row]
            for row in sheet.iter_rows(values_only=True)
        ]
        workbook.close()
    else:
        rows = [
            [clean_text(cell) for cell in row]
            for row in csv.reader(_decode(path).splitlines())
        ]
    rows = [row for row in rows if any(cell != "" for cell in row)]
    if not rows:
        return []
    mapping = _header_map(rows[0])
    if "name" not in mapping:
        raise ValueError(f"{path.name}: 未找到成员名列")
    members: list[Member] = []
    for index, row in enumerate(rows[1:], start=1):
        def get(field: str) -> str:
            column = mapping.get(field)
            return row[column] if column is not None and column < len(row) else ""

        name = display_name(get("name"))
        if not name:
            continue
        members.append(
            Member(
                name=name,
                seq=parse_int(get("seq")) or index,
                server=display_name(get("server")),
                role=display_name(get("role")),
                certified=display_name(get("certified")),
                level=parse_int(get("level")),
                school=normalize_school(get("school")),
                power=parse_int(get("power")),
                joined_raw=display_name(get("joined")),
                joined_days=parse_days_ago(get("joined")),
                last_online=display_name(get("online")),
                source=path.name,
                confidence=1.0,
                raw={"cells": row},
            )
        )
    return members


def merge_members(primary: list[Member], secondary: list[Member]) -> list[Member]:
    """同名成员合并，primary 中的非空字段优先。"""
    result: dict[str, Member] = {}
    for member in primary + secondary:
        key = match_key(member.name)
        if not key:
            continue
        if key not in result:
            result[key] = member
            continue
        current = result[key]
        for field in (
            "seq",
            "server",
            "role",
            "certified",
            "level",
            "school",
            "power",
            "joined_raw",
            "joined_days",
            "last_online",
        ):
            if is_missing(getattr(current, field)) and not is_missing(
                getattr(member, field)
            ):
                setattr(current, field, getattr(member, field))
    return sorted(
        result.values(),
        key=lambda member: (
            member.seq is None,
            member.seq or 999999,
            member.name,
        ),
    )


def member_rows_for_audit(members: list[Member]) -> list[dict[str, Any]]:
    return [
        {
            "seq": member.seq,
            "name": member.name,
            "server": member.server,
            "role": member.role,
            "school": member.school,
            "power": member.power,
            "joined": member.joined_raw,
            "online": member.last_online,
            "source": member.source,
        }
        for member in members
    ]
