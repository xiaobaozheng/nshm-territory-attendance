from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .analysis import Analysis, build_analysis
from .battle_csv import parse_battle_csv_details
from .corrections import CorrectionBook, load_name_aliases
from .excel_report import build_excel, summarize_import_audits
from .importers import import_battle_screenshots, import_member_screenshots
from .models import Member, ParsedTable, WarRow
from .normalize import is_missing, match_key
from .roster_import import import_roster_file, member_rows_for_audit, merge_members


ProgressCallback = Callable[[str], None]


@dataclass
class BuildConfig:
    output: Path
    club: str = ""
    week: str = ""
    report_date: str = ""
    member_screenshots: list[Path] = field(default_factory=list)
    battle_screenshots: list[Path] = field(default_factory=list)
    battle_csvs: list[Path] = field(default_factory=list)
    roster_file: Path | None = None
    corrections_file: Path | None = None
    aliases_file: Path | None = None
    cache_dir: Path | None = None
    assume_roster_complete: bool = False
    audit_json: Path | None = None


@dataclass
class BuildResult:
    output: Path
    analysis: Analysis
    member_count: int
    war_row_count: int
    warnings: list[str]
    audits: list[dict[str, str]]


def run_build(config: BuildConfig, progress: ProgressCallback | None = None) -> BuildResult:
    def notify(message: str) -> None:
        if progress:
            progress(message)

    corrections = CorrectionBook.from_csv(config.corrections_file)
    aliases = load_name_aliases(config.aliases_file)
    warnings: list[str] = []
    member_tables: list[ParsedTable] = []
    battle_tables: list[ParsedTable] = []
    members: list[Member] = []
    war_rows: list[WarRow] = []
    declared_member_total: int | None = None
    roster_complete = False
    battle_complete = False

    if config.member_screenshots:
        notify(f"正在识别 {len(config.member_screenshots)} 张成员截图…")
        imported = import_member_screenshots(
            config.member_screenshots,
            cache_dir=config.cache_dir,
            corrections=corrections,
        )
        members.extend(imported.members)
        member_tables.extend(imported.member_tables)
        warnings.extend(imported.warnings)
        declared_member_total = imported.declared_member_total
        roster_complete = imported.roster_complete

    if config.roster_file:
        notify(f"正在读取成员名单 {config.roster_file.name}…")
        manual_members = import_roster_file(config.roster_file)
        if not manual_members:
            raise ValueError(f"成员名单为空：{config.roster_file.name}")
        members = merge_members(manual_members, members)
        if declared_member_total is None:
            # 名单文件本身没有“俱乐部总人数”，无法自动校验是否全员。
            roster_complete = True
            warnings.append(
                f"成员名单来自文件 {config.roster_file.name}（{len(members)} 人），"
                "文件未提供俱乐部总人数，名单完整性无法自动校验。"
            )
        else:
            roster_complete = len(members) >= declared_member_total
            if not roster_complete:
                warnings.append(
                    f"成员名单只覆盖 {len(members)}/{declared_member_total} 人，"
                    "未覆盖的成员不会出现在缺勤名单里。"
                )

    if config.battle_csvs:
        csv_completeness: list[bool] = []
        for path in config.battle_csvs:
            notify(f"正在解析原生战报 {path.name}…")
            parsed = parse_battle_csv_details(path, target_club=config.club)
            war_rows.extend(parsed.rows)
            warnings.extend(parsed.warnings)
            csv_completeness.append(parsed.complete)
        battle_complete = bool(war_rows) and bool(csv_completeness) and all(csv_completeness)

    if config.battle_screenshots:
        notify(f"正在识别 {len(config.battle_screenshots)} 张战报截图…")
        imported = import_battle_screenshots(
            config.battle_screenshots,
            cache_dir=config.cache_dir,
            corrections=corrections,
        )
        if config.club:
            imported.war_rows = [
                row
                for row in imported.war_rows
                if not row.club or display_key(row.club) == display_key(config.club)
            ]
        war_rows.extend(imported.war_rows)
        battle_tables.extend(imported.battle_tables)
        warnings.extend(imported.warnings)

    if not members:
        raise ValueError("没有读取到任何成员，请导入成员管理截图或成员 CSV/XLSX。")
    if not war_rows:
        raise ValueError("没有读取到任何战报角色，请导入原生战报 CSV 或战报截图。")

    members = _dedupe_members(members)
    war_rows = _merge_war_rows(war_rows)
    if config.assume_roster_complete:
        roster_complete = True
        if declared_member_total is None:
            declared_member_total = len(members)

    notify("正在匹配成员、计算参与状态与表现评分…")
    analysis = build_analysis(
        members,
        war_rows,
        club=config.club,
        week=config.week,
        report_date=config.report_date or None,
        battle_complete=battle_complete,
        roster_complete=roster_complete,
        declared_member_total=declared_member_total,
        aliases=aliases,
        source_notes=warnings,
    )
    audits = summarize_import_audits(member_tables + battle_tables)
    source_files = [
        str(path)
        for path in (
            config.member_screenshots
            + config.battle_screenshots
            + config.battle_csvs
            + ([config.roster_file] if config.roster_file else [])
        )
    ]
    notify("正在生成 Excel 报表…")
    build_excel(
        analysis,
        config.output,
        source_files=source_files,
        import_warnings=warnings,
        table_audits=audits,
    )
    if config.audit_json:
        notify("正在写入识别审计 JSON…")
        config.audit_json.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "club": config.club,
            "week": config.week,
            "report_date": analysis.report_date,
            "members": member_rows_for_audit(members),
            "war_rows": [_war_row_dict(row) for row in war_rows],
            "compared": [
                {
                    "name": item.member.name,
                    "status": item.status,
                    "score": item.score,
                    "grade": item.grade,
                    "match_type": item.match_type,
                    "note": item.note,
                }
                for item in analysis.compared
            ],
            "warnings": warnings,
            "battle_complete": battle_complete,
            "roster_complete": roster_complete,
            "declared_member_total": declared_member_total,
        }
        config.audit_json.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    notify(f"完成：{config.output}")
    return BuildResult(
        output=config.output,
        analysis=analysis,
        member_count=len(members),
        war_row_count=len(war_rows),
        warnings=warnings,
        audits=audits,
    )


def display_key(value: str) -> str:
    return match_key(value)


def _dedupe_members(members: list[Member]) -> list[Member]:
    return merge_members(members, [])


def _merge_war_rows(rows: list[WarRow]) -> list[WarRow]:
    merged: dict[str, WarRow] = {}
    for row in rows:
        key = match_key(row.name)
        if not key:
            continue
        current = merged.get(key)
        if current is None:
            merged[key] = row
            continue
        for field in (
            "school",
            "club",
            "kill",
            "assist",
            "contribution",
            "damage",
            "armor_break",
            "building_damage",
            "core_damage",
            "tower_break",
            "heal",
            "serious_injury",
            "tank",
            "revive",
            "resource",
            "fire_bone",
            "rank_strategy",
            "rank_output",
            "rank_heal",
        ):
            if is_missing(getattr(current, field)) and not is_missing(
                getattr(row, field)
            ):
                setattr(current, field, getattr(row, field))
        current.raw.setdefault("sources", []).append(row.source)
        if current.confidence is None:
            current.confidence = row.confidence
    return sorted(
        merged.values(),
        key=lambda row: (
            row.rank_strategy or row.rank_output or row.rank_heal or 9999,
            row.name,
        ),
    )


def _war_row_dict(row: WarRow) -> dict[str, object]:
    return {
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
        "confidence": row.confidence,
    }
