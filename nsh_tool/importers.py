from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .corrections import CorrectionBook
from .models import Member, ParsedTable, WarRow
from .normalize import (
    display_name,
    is_missing,
    match_key,
    normalize_school,
    parse_days_ago,
    parse_int,
)
from .ocr_tables import parse_battle_screenshot, parse_member_screenshot


@dataclass
class ImportResult:
    members: list[Member] = field(default_factory=list)
    war_rows: list[WarRow] = field(default_factory=list)
    member_tables: list[ParsedTable] = field(default_factory=list)
    battle_tables: list[ParsedTable] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    declared_member_total: int | None = None
    battle_complete: bool = False
    roster_complete: bool = False


def import_member_screenshots(
    paths: list[Path],
    *,
    cache_dir: Path | None = None,
    corrections: CorrectionBook | None = None,
) -> ImportResult:
    result = ImportResult()
    members_by_key: dict[str, Member] = {}
    for path in paths:
        table = parse_member_screenshot(
            path, cache_dir=cache_dir, corrections=corrections
        )
        result.member_tables.append(table)
        result.warnings.extend(f"{path.name}: {warning}" for warning in table.warnings)
        if table.declared_total is not None:
            result.declared_member_total = max(
                result.declared_member_total or 0, table.declared_total
            )
        for row in table.rows:
            member = Member(
                name=row["name"],
                seq=parse_int(row.get("seq")),
                server=display_name(row.get("server")),
                role=display_name(row.get("role")),
                certified=display_name(row.get("certified")),
                level=parse_int(row.get("level")),
                school=normalize_school(row.get("school")),
                power=parse_int(row.get("power")),
                joined_raw=display_name(row.get("joined")),
                joined_days=parse_days_ago(row.get("joined")),
                last_online=display_name(row.get("online")),
                source=table.source,
                confidence=row.get("confidence"),
                raw=row,
            )
            key = match_key(member.name)
            if not key:
                continue
            current = members_by_key.get(key)
            if current is None:
                members_by_key[key] = member
                continue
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
    result.members = list(members_by_key.values())
    result.members.sort(
        key=lambda member: (
            member.seq is None,
            member.seq or 999999,
            member.name,
        )
    )
    result.roster_complete = bool(
        result.declared_member_total
        and len(result.members) >= result.declared_member_total
    )
    return result


def import_battle_screenshots(
    paths: list[Path],
    *,
    cache_dir: Path | None = None,
    corrections: CorrectionBook | None = None,
) -> ImportResult:
    """读取截图榜单，作为原生 CSV 不可用时的兜底路径。"""
    result = ImportResult()
    merged: dict[str, WarRow] = {}
    for path in paths:
        table = parse_battle_screenshot(
            path, cache_dir=cache_dir, corrections=corrections
        )
        result.battle_tables.append(table)
        result.warnings.extend(f"{path.name}: {warning}" for warning in table.warnings)
        if not table.rows:
            continue
        mode = table.mode
        for row in table.rows:
            key = match_key(row["name"])
            if not key:
                continue
            war = merged.get(key)
            if war is None:
                war = WarRow(
                    name=row["name"],
                    school=normalize_school(row.get("school")),
                    club=display_name(row.get("club")),
                    source=table.source,
                    confidence=row.get("confidence"),
                    raw={"modes": {}},
                )
                merged[key] = war
            war.school = war.school or normalize_school(row.get("school"))
            war.club = war.club or display_name(row.get("club"))
            war.confidence = (
                min(war.confidence, row["confidence"])
                if war.confidence is not None and row.get("confidence") is not None
                else war.confidence or row.get("confidence")
            )
            war.raw.setdefault("modes", {})[mode] = row
            war.raw.setdefault("sources", []).append(table.source)
            if mode == "strategy":
                war.rank_strategy = parse_int(row.get("rank"))
                war.kill = parse_int(row.get("kill"))
                war.assist = parse_int(row.get("assist"))
                war.contribution = parse_int(row.get("contribution"))
            elif mode == "output":
                war.rank_output = parse_int(row.get("rank"))
                war.damage = parse_int(row.get("damage"))
                war.building_damage = parse_int(row.get("building_damage"))
                war.core_damage = parse_int(row.get("core_damage"))
            elif mode == "healing":
                war.rank_heal = parse_int(row.get("rank"))
                war.heal = parse_int(row.get("heal"))
                war.serious_injury = parse_int(row.get("serious_injury"))
                war.tank = parse_int(row.get("tank"))
    result.war_rows = sorted(
        merged.values(),
        key=lambda row: (
            row.rank_strategy or row.rank_output or row.rank_heal or 9999,
            row.name,
        ),
    )
    # 截图只有当前视口/榜单顶部，不能据此断言任何成员“未参战”。
    result.battle_complete = False
    return result


def save_import_audit(result: ImportResult, path: Path) -> None:
    payload = {
        "members": [
            {
                "name": member.name,
                "seq": member.seq,
                "server": member.server,
                "role": member.role,
                "level": member.level,
                "school": member.school,
                "power": member.power,
                "joined": member.joined_raw,
                "online": member.last_online,
                "source": member.source,
                "confidence": member.confidence,
            }
            for member in result.members
        ],
        "war_rows": [
            {
                "name": row.name,
                "school": row.school,
                "club": row.club,
                "kill": row.kill,
                "assist": row.assist,
                "contribution": row.contribution,
                "damage": row.damage,
                "building_damage": row.building_damage,
                "core_damage": row.core_damage,
                "heal": row.heal,
                "serious_injury": row.serious_injury,
                "tank": row.tank,
                "rank_strategy": row.rank_strategy,
                "rank_output": row.rank_output,
                "rank_heal": row.rank_heal,
                "source": row.source,
            }
            for row in result.war_rows
        ],
        "warnings": result.warnings,
        "declared_member_total": result.declared_member_total,
        "battle_complete": result.battle_complete,
        "roster_complete": result.roster_complete,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
