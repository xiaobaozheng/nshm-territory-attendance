from __future__ import annotations

import csv
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .analysis import Analysis, build_analysis
from .excel_report import build_excel, summarize_import_audits
from .screen_scanner import BattleScan, MemberScan


@dataclass
class LiveBuildResult:
    output: Path
    csv_paths: list[Path]
    analysis: Analysis
    warnings: list[str] = field(default_factory=list)


def run_live_build(
    member_scan: MemberScan,
    battle_scan: BattleScan,
    *,
    output: Path,
    club: str = "",
    week: str = "",
    report_date: str = "",
    aliases: dict[str, str] | None = None,
) -> LiveBuildResult:
    report_date = report_date or date.today().isoformat()
    members = member_scan.members
    war_rows = battle_scan.war_rows
    if not members:
        raise ValueError("没有抓取到成员，无法生成报表。")
    if not war_rows:
        raise ValueError("没有抓取到战报角色，无法生成报表。")

    declared = member_scan.declared_total
    roster_complete = bool(
        member_scan.complete and declared and len(members) >= declared
    )
    roster_assumed = bool(member_scan.assumed_complete and not roster_complete)
    if roster_assumed:
        roster_complete = True
    battle_assumed = bool(battle_scan.assumed_complete and not battle_scan.complete)
    battle_complete = bool(battle_scan.complete or battle_assumed)
    warnings = [*member_scan.warnings, *battle_scan.warnings]

    analysis = build_analysis(
        members,
        war_rows,
        club=club,
        week=week,
        report_date=report_date,
        battle_complete=battle_complete,
        roster_complete=roster_complete,
        battle_assumed=battle_assumed,
        roster_assumed=roster_assumed,
        declared_member_total=declared,
        aliases=aliases or {},
        source_notes=warnings,
        full_attendance_scan=True,
    )
    if member_scan.online_count is not None:
        analysis.overview["在线人数"] = member_scan.online_count
    analysis.overview["成员界面上限"] = member_scan.capacity
    if not battle_complete:
        analysis.quality_issues.insert(
            0,
            {
                "级别": "高",
                "问题": "战报抓取未完整结束",
                "说明": "三组榜单没有全部通过排名连续与到底校验，未命中成员统一标记为“待核对”，不会判为缺勤。",
            },
        )
    if not roster_complete:
        analysis.quality_issues.insert(
            0,
            {
                "级别": "高",
                "问题": "成员名单未抓全",
                "说明": (
                    f"识别到 {len(members)} 人"
                    + (f"，界面显示 {declared} 人" if declared else "，未识别到总人数")
                    + "；请重新抓取成员页后再生成考勤结论。"
                ),
            },
        )

    if battle_assumed:
        analysis.quality_issues.insert(
            0,
            {
                "级别": "中",
                "问题": "战报完整性为人工确认",
                "说明": "三组榜单未经自动校验通过，是操作者在界面上确认已抓全；请保留原始截图备查。",
            },
        )
    if roster_assumed:
        analysis.quality_issues.insert(
            0,
            {
                "级别": "中",
                "问题": "名单完整性为人工确认",
                "说明": (
                    f"识别到 {len(members)} 人"
                    + (f"，界面显示 {declared} 人" if declared else "，未识别到总人数")
                    + "，是操作者确认名单完整；缺勤结论请再核对一次名单。"
                ),
            },
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    token = f"{os.getpid()}_{int(time.time() * 1000)}"
    temp_output = output.parent / f".{output.stem}.{token}.tmp.xlsx"
    csv_paths = [
        output.parent / f"{output.stem}_成员名单.csv",
        output.parent / f"{output.stem}_战报原始数据.csv",
        output.parent / f"{output.stem}_出勤对比.csv",
    ]
    audit_path = output.with_suffix(".audit.json")
    temp_dir = output.parent / f".tmp_{output.stem}_{token}"
    temp_dir.mkdir(parents=True, exist_ok=True)
    committed = False
    try:
        build_excel(
            analysis,
            temp_output,
            source_files=[str(path) for path in csv_paths],
            import_warnings=warnings,
            table_audits=summarize_import_audits(
                member_scan.tables + battle_scan.tables
            ),
        )
        staged_csvs = export_live_csvs(
            analysis,
            temp_dir,
            prefix=output.stem,
            member_tables=member_scan.tables,
            battle_tables=battle_scan.tables,
        )
        staged_audit = temp_dir / audit_path.name
        staged_audit.write_text(
            json.dumps(
                _audit_payload(analysis, member_scan, battle_scan),
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        targets = [temp_output, *staged_csvs, staged_audit]
        _ensure_writable([output, *csv_paths, audit_path])
        for staged in targets:
            destination = (
                output if staged == temp_output else output.parent / staged.name
            )
            staged.replace(destination)
        committed = True
    except PermissionError as exc:
        raise ValueError(
            f"输出文件正在被占用，请先关闭 Excel/CSV：{output}\n"
            f"本次生成的内容保留在：{temp_dir}"
        ) from exc
    except Exception:
        temp_output.unlink(missing_ok=True)
        raise
    finally:
        if committed:
            shutil.rmtree(temp_dir, ignore_errors=True)
        _cleanup_stale_temp_dirs(output.parent)
    return LiveBuildResult(
        output=output,
        csv_paths=csv_paths,
        analysis=analysis,
        warnings=warnings,
    )


def _ensure_writable(paths: list[Path]) -> None:
    """在替换前先确认目标文件没有被 Excel 等程序独占。"""
    for path in paths:
        if not path.exists():
            continue
        try:
            with path.open("a+b"):
                pass
        except PermissionError as exc:
            raise PermissionError(str(path)) from exc


def _cleanup_stale_temp_dirs(directory: Path) -> None:
    """清理一天前中断留下的临时目录，避免长期堆积。"""
    cutoff = time.time() - 24 * 3600
    try:
        entries = list(directory.glob(".tmp_*"))
    except OSError:
        return
    for entry in entries:
        try:
            if entry.is_dir() and entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            continue


def export_live_csvs(
    analysis: Analysis,
    directory: Path,
    *,
    prefix: str = "",
    member_tables,
    battle_tables,
) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    prefix = f"{prefix}_" if prefix else ""
    paths = [
        directory / f"{prefix}成员名单.csv",
        directory / f"{prefix}战报原始数据.csv",
        directory / f"{prefix}出勤对比.csv",
    ]
    with paths[0].open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["序号", "成员", "服务器", "职位", "认证", "等级", "职业", "总战力", "加入时间", "加入天数", "上次在线", "OCR置信度", "来源"]
        )
        for member in analysis.members:
            writer.writerow(
                [
                    member.seq,
                    member.name,
                    member.server,
                    member.role,
                    member.certified,
                    member.level,
                    member.school,
                    member.power,
                    member.joined_raw,
                    member.joined_days,
                    member.last_online,
                    member.confidence,
                    member.source,
                ]
            )

    with paths[1].open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["榜单", "排名", "角色", "流派", "俱乐部", "击败", "助攻", "总贡献", "对玩家伤害", "对建筑伤害", "摧毁核心", "治疗", "重伤", "承伤", "OCR置信度", "来源截图", "同排名行数"]
        )
        mode_labels = {"strategy": "战略", "output": "输出", "healing": "治疗"}
        merged_rows: dict[tuple[str, int], tuple[dict, object, int]] = {}
        for table in battle_tables:
            if not table.rows:
                continue
            for row in table.rows:
                rank = row.get("rank")
                if rank is None:
                    continue
                key = (table.mode, int(rank))
                current = merged_rows.get(key)
                if current is None:
                    merged_rows[key] = (row, table, 1)
                    continue
                old_row, old_table, count = current
                if (row.get("confidence") or 0) > (old_row.get("confidence") or 0):
                    merged_rows[key] = (row, table, count + 1)
                else:
                    merged_rows[key] = (old_row, old_table, count + 1)
        for (mode, rank), (row, table, count) in sorted(
            merged_rows.items(),
            key=lambda item: (
                {"strategy": 0, "output": 1, "healing": 2}.get(item[0][0], 9),
                item[0][1],
            ),
        ):
            writer.writerow(
                [
                    mode_labels.get(mode, mode),
                    rank,
                    row.get("name"),
                    row.get("school"),
                    row.get("club"),
                    row.get("kill"),
                    row.get("assist"),
                    row.get("contribution"),
                    row.get("damage"),
                    row.get("building_damage"),
                    row.get("core_damage"),
                    row.get("heal"),
                    row.get("serious_injury"),
                    row.get("tank"),
                    row.get("confidence"),
                    table.source,
                    count,
                ]
            )

    with paths[2].open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "名单序号",
                "成员",
                "服务器",
                "职位",
                "职业",
                "总战力",
                "加入时间",
                "上次在线",
                "出勤判定",
                "命中榜单",
                "策略排名",
                "输出排名",
                "治疗排名",
                "击败",
                "助攻",
                "总贡献",
                "对玩家伤害",
                "对建筑伤害",
                "摧毁核心",
                "治疗",
                "重伤",
                "承伤",
                "综合评分",
                "表现评价",
                "匹配方式",
                "数据完整度",
                "备注",
                "OCR提示",
                "OCR置信度",
                "来源",
            ]
        )
        for item in analysis.compared:
            war = item.war
            writer.writerow(
                [
                    item.member.seq,
                    item.member.name,
                    item.member.server,
                    item.member.role,
                    item.member.school,
                    item.member.power,
                    item.member.joined_raw,
                    item.member.last_online,
                    item.attendance,
                    "、".join(item.boards),
                    war.rank_strategy if war else None,
                    war.rank_output if war else None,
                    war.rank_heal if war else None,
                    war.kill if war else None,
                    war.assist if war else None,
                    war.contribution if war else None,
                    war.damage if war else None,
                    war.building_damage if war else None,
                    war.core_damage if war else None,
                    war.heal if war else None,
                    war.serious_injury if war else None,
                    war.tank if war else None,
                    item.score,
                    item.grade,
                    {
                        "exact": "精确",
                        "fuzzy": "模糊",
                        "ambiguous": "重名",
                        "unmatched": "未匹配",
                    }.get(item.match_type, item.match_type),
                    round(item.data_completeness, 3),
                    item.note,
                    item.ocr_note,
                    item.member.confidence,
                    item.member.source,
                ]
            )
    return paths


def _audit_payload(
    analysis: Analysis,
    member_scan: MemberScan,
    battle_scan: BattleScan,
) -> dict:
    return {
        "club": analysis.club,
        "week": analysis.week,
        "report_date": analysis.report_date,
        "member_scan": {
            "online": member_scan.online_count,
            "declared_total": member_scan.declared_total,
            "capacity": member_scan.capacity,
            "complete": member_scan.complete,
            "assumed_complete": member_scan.assumed_complete,
            "count": len(member_scan.members),
            "roster_complete": analysis.roster_complete,
            "warnings": member_scan.warnings,
        },
        "battle_scan": {
            "complete": battle_scan.complete,
            "assumed_complete": battle_scan.assumed_complete,
            "mode_counts": battle_scan.mode_counts,
            "mode_complete": battle_scan.mode_complete,
            "mode_failed": battle_scan.mode_failed,
            "warnings": battle_scan.warnings,
        },
        "members": [
            {
                "seq": member.seq,
                "name": member.name,
                "school": member.school,
                "power": member.power,
                "joined": member.joined_raw,
                "online": member.last_online,
                "confidence": member.confidence,
                "ocr_name": member.raw.get("ocr_name", member.name),
                "manual_edit": bool(member.raw.get("manual_edit")),
            }
            for member in analysis.members
        ],
        "compared": [
            {
                "name": item.member.name,
                "attendance": item.attendance,
                "status": item.status,
                "match_type": item.match_type,
                "match_score": round(item.match_score, 4),
                "boards": item.boards,
                "score": item.score,
                "note": item.note,
                "ocr_note": item.ocr_note,
            }
            for item in analysis.compared
        ],
        "war_rows": [
            {
                "name": row.name,
                "school": row.school,
                "club": row.club,
                "rank_strategy": row.rank_strategy,
                "rank_output": row.rank_output,
                "rank_heal": row.rank_heal,
                "kill": row.kill,
                "assist": row.assist,
                "contribution": row.contribution,
                "damage": row.damage,
                "heal": row.heal,
                "tank": row.tank,
            }
            for row in analysis.war_rows
        ],
        "compared": [
            {
                "name": item.member.name,
                "attendance": item.attendance,
                "boards": item.boards,
                "match_type": item.match_type,
                "note": item.note,
            }
            for item in analysis.compared
        ],
        "quality_issues": analysis.quality_issues,
    }
