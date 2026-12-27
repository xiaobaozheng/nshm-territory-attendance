from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from statistics import mean, median
from typing import Any, Iterable

from .models import MatchResult, Member, WarRow
from .normalize import fuzzy_score, is_missing, match_key


@dataclass
class ComparedMember:
    member: Member
    war: WarRow | None
    status: str
    match_type: str
    match_score: float
    attendance: str = ""
    boards: list[str] = field(default_factory=list)
    ocr_note: str = ""
    note: str = ""
    role_bucket: str = ""
    score: float | None = None
    grade: str = ""
    percentile: float | None = None
    kda: float | None = None
    per_death_damage: float | None = None
    survival: float | None = None
    data_completeness: float = 0.0
    metrics_percentiles: dict[str, float] = field(default_factory=dict)


def seq_order(items: Iterable[ComparedMember]) -> list[ComparedMember]:
    """按游戏“成员管理”列表的序号排序，方便对着游戏一列一列核对。

    没抓到序号的成员排在最后，并保持它们原有的相对顺序。
    """
    return sorted(items, key=lambda item: (item.member.seq is None, item.member.seq or 0))


@dataclass
class Analysis:
    club: str
    week: str
    report_date: str
    members: list[Member]
    war_rows: list[WarRow]
    compared: list[ComparedMember]
    unmatched_war: list[WarRow]
    battle_complete: bool
    roster_complete: bool
    declared_member_total: int | None
    class_summary: list[dict[str, Any]]
    overview: dict[str, Any]
    quality_issues: list[dict[str, str]]
    source_notes: list[str] = field(default_factory=list)
    battle_assumed: bool = False
    roster_assumed: bool = False


def _percentile(values: list[float], value: float | None) -> float | None:
    if value is None or not values:
        return None
    below = sum(1 for item in values if item < value)
    equal = sum(1 for item in values if item == value)
    return 100.0 * (below + 0.5 * equal) / len(values)


def _available_percentile(
    rows: list[WarRow], attr: str, value: int | None
) -> float | None:
    if value is None:
        return None
    values = [
        float(getattr(row, attr))
        for row in rows
        if getattr(row, attr) is not None
    ]
    return _percentile(values, float(value))


def _role_bucket(war: WarRow) -> str:
    school = war.school or ""
    heal = war.heal or 0
    damage = war.damage or 0
    if school == "素问":
        return "治疗"
    if school == "鸿音" and heal > 0 and heal >= damage * 0.25:
        return "治疗"
    if school in {"铁衣", "血河"}:
        return "承伤"
    return "输出"


def _weighted_score(parts: list[tuple[float | None, float]]) -> float | None:
    available = [(value, weight) for value, weight in parts if value is not None]
    if not available:
        return None
    total_weight = sum(weight for _, weight in available)
    return sum(value * weight for value, weight in available) / total_weight


def _grade(score: float | None) -> str:
    if score is None:
        return "—"
    if score >= 90:
        return "核心"
    if score >= 75:
        return "优秀"
    if score >= 55:
        return "稳定"
    if score >= 35:
        return "偏下"
    return "待提升"


LOW_NAME_CONFIDENCE = 0.70

# 成员页多帧投票打平时，字段名对应的中文列名。
_CONFLICT_LABELS = {"school": "职业", "power": "总战力"}


def name_confidence(member: Member) -> float | None:
    """姓名单元格的置信度比整行平均值可靠；没有单元格分数时退回整行分数。"""
    cell = (member.raw.get("cell_confidence") or {}).get("name")
    if isinstance(cell, (int, float)):
        return float(cell)
    return member.confidence


def confidence_cutoff(members: list[Member]) -> float:
    """按本次名单的相对水平定阈值，避免不同截图整体分数差异导致全员被标。"""
    values = [
        value
        for value in (name_confidence(member) for member in members)
        if value is not None
    ]
    if not values:
        return 0.99
    return max(0.85, min(0.99, median(values) - 0.01))


def is_low_confidence(member: Member, cutoff: float = 0.99) -> bool:
    if member.raw.get("manual_edit") or member.raw.get("attendance_confirmed"):
        # 人工核对页改过姓名，或在第 5 步勾选“姓名无误”，都视为已确认。
        return False
    cell = (member.raw.get("cell_confidence") or {}).get("name")
    if isinstance(cell, (int, float)):
        return float(cell) < LOW_NAME_CONFIDENCE
    value = member.confidence
    return value is not None and value < cutoff


def _match_members(
    members: list[Member],
    war_rows: list[WarRow],
    aliases: dict[str, str],
    fuzzy_threshold: float = 0.86,
) -> tuple[list[MatchResult], list[WarRow]]:
    member_by_key = {match_key(member.name): member for member in members}
    key_counts = Counter(match_key(member.name) for member in members)
    blocked_keys = {key for key, count in key_counts.items() if count > 1}
    member_keys = [key for key in member_by_key if key not in blocked_keys]
    matches: list[MatchResult] = []
    exact_keys: set[str] = set()
    unmatched: list[WarRow] = []

    # 第一轮只做精确匹配：同一成员出现在多张榜单时也要全部命中，
    # 否则第二行会被挤到模糊匹配、甚至抢走另一个名字相近的成员。
    for war in war_rows:
        candidate_name = aliases.get(war.name, war.name)
        key = match_key(candidate_name)
        member = None if key in blocked_keys else member_by_key.get(key)
        if member:
            exact_keys.add(match_key(member.name))
            matches.append(
                MatchResult(
                    member=member,
                    war=war,
                    match_type="exact",
                    score=1.0,
                )
            )
        else:
            unmatched.append(war)

    # 第二轮才对剩余行做模糊匹配，且不得覆盖已经精确命中的成员。
    pending = unmatched
    unmatched = []
    fuzzy_used: set[str] = set()
    for war in pending:
        candidate_name = aliases.get(war.name, war.name)
        key = match_key(candidate_name)
        if key in blocked_keys:
            unmatched.append(war)
            continue
        scored = sorted(
            (
                (fuzzy_score(candidate_name, member_by_key[item].name), item)
                for item in member_keys
                if item not in exact_keys and item not in fuzzy_used
            ),
            reverse=True,
        )
        if not scored:
            unmatched.append(war)
            continue
        best_score, best_key = scored[0]
        # 短名（2-4 字）差一个字相似度就有 0.89，必须要求更高的相似度。
        shortest = min(len(key), len(best_key))
        threshold = fuzzy_threshold if shortest >= 5 else max(fuzzy_threshold, 0.92)
        if best_score < threshold:
            unmatched.append(war)
            continue
        second_score = scored[1][0] if len(scored) > 1 else 0.0
        if best_score - second_score < 0.06:
            unmatched.append(war)
            continue
        member = member_by_key[best_key]
        fuzzy_used.add(best_key)
        matches.append(
            MatchResult(
                member=member,
                war=war,
                match_type="fuzzy",
                score=best_score,
                note=f"模糊匹配：{war.name} → {member.name}（相似度 {best_score:.0%}）",
            )
        )
    return matches, unmatched


def _merge_war_data(target: WarRow, source: WarRow) -> None:
    """同一成员跨多个榜单/多行时合并数据，保留合法的 0 值。"""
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
    ):
        if is_missing(getattr(target, field)) and not is_missing(getattr(source, field)):
            setattr(target, field, getattr(source, field))
    for field in ("rank_strategy", "rank_output", "rank_heal"):
        current = getattr(target, field)
        other = getattr(source, field)
        if current is None:
            setattr(target, field, other)
        elif other is not None:
            setattr(target, field, min(current, other))
    if is_missing(target.confidence) and not is_missing(source.confidence):
        target.confidence = source.confidence
    target.raw.setdefault("sources", []).append(source.source)


def build_analysis(
    members: list[Member],
    war_rows: list[WarRow],
    *,
    club: str = "",
    week: str = "",
    report_date: str | None = None,
    battle_complete: bool,
    roster_complete: bool,
    battle_assumed: bool = False,
    roster_assumed: bool = False,
    declared_member_total: int | None = None,
    aliases: dict[str, str] | None = None,
    source_notes: Iterable[str] = (),
    full_attendance_scan: bool = False,
) -> Analysis:
    aliases = aliases or {}
    cutoff = confidence_cutoff(members)
    report_date = report_date or date.today().isoformat()
    matches, unmatched_war = _match_members(members, war_rows, aliases)
    matched_by_member: dict[str, MatchResult] = {}
    for match in matches:
        if not match.member:
            continue
        key = match_key(match.member.name)
        current = matched_by_member.get(key)
        if current is None:
            matched_by_member[key] = match
            continue
        if current.war and match.war:
            _merge_war_data(current.war, match.war)
        if match.match_type == "fuzzy":
            current.match_type = "fuzzy"
            current.score = min(current.score, match.score)
            current.note = "；".join(item for item in (current.note, match.note) if item)

    name_counts = Counter(match_key(member.name) for member in members)
    duplicate_keys = {key for key, count in name_counts.items() if count > 1}

    compared: list[ComparedMember] = []
    for member in members:
        member_key = match_key(member.name)
        match = matched_by_member.get(member_key)
        duplicate_name = member_key in duplicate_keys
        if match and match.war:
            war = match.war
            role_bucket = _role_bucket(war)
        else:
            war = None
            role_bucket = ""
        boards: list[str] = []
        if war is not None:
            if war.rank_strategy is not None:
                boards.append("战略")
            if war.rank_output is not None:
                boards.append("输出")
            if war.rank_heal is not None:
                boards.append("治疗")
        if duplicate_name:
            attendance = "待核对"
        elif war is not None:
            attendance = "待核对" if match and match.match_type == "fuzzy" else "已出勤"
        elif battle_complete and roster_complete:
            attendance = "缺勤"
        else:
            attendance = "待核对"
        # 战报里能精确对上同名角色，说明两边 OCR 都读对了，不再因为名单截图分数偏低而打回。
        confirmed_by_battle = match is not None and match.match_type == "exact"
        if (
            attendance in {"缺勤", "已出勤"}
            and not confirmed_by_battle
            and is_low_confidence(member, cutoff)
        ):
            attendance = "待核对"
        if duplicate_name:
            status = "待确认（名单重名）"
        elif attendance == "缺勤":
            status = "未参战"
        elif attendance == "已出勤":
            status = "已参战"
        else:
            status = "待确认（数据不完整或姓名不确定）"
        ocr_note = ""
        if is_low_confidence(member, cutoff):
            ocr_note = (
                f"成员截图置信度偏低 {(name_confidence(member) or 0):.0%}，建议核对姓名"
            )
        if duplicate_name:
            ocr_note = (ocr_note + "；" if ocr_note else "") + "名单存在重名，无法区分"
        if match and match.note:
            ocr_note = (ocr_note + "；" if ocr_note else "") + match.note
        if war is not None and war.raw.get("imputed"):
            missing = "、".join(war.raw["imputed"])
            ocr_note = (ocr_note + "；" if ocr_note else "") + f"空缺字段按 0 处理：{missing}"
        conflicts = member.raw.get("field_conflicts") or []
        if conflicts:
            labels = "、".join(_CONFLICT_LABELS.get(field, field) for field in conflicts)
            ocr_note = (ocr_note + "；" if ocr_note else "") + (
                f"成员截图多帧读数不一致（{labels}），建议核对"
            )
        compared.append(
            ComparedMember(
                member=member,
                war=war,
                status=status,
                match_type=(
                    "ambiguous"
                    if duplicate_name
                    else (match.match_type if match else "unmatched")
                ),
                match_score=match.score if match else 0.0,
                attendance=attendance,
                boards=boards,
                ocr_note=ocr_note,
                note=match.note if match else "",
                role_bucket=role_bucket,
            )
        )

    participants = [row for row in compared if row.war is not None]
    for item in participants:
        war = item.war
        assert war is not None
        if war.serious_injury is None:
            # 重伤数缺失时不能按 0 计算，否则生存率恒为 1、每死输出等于总伤害。
            item.kda = None
            item.per_death_damage = None
            item.survival = None
        else:
            item.kda = ((war.kill or 0) + (war.assist or 0)) / max(
                1, war.serious_injury
            )
            if war.damage is not None:
                item.per_death_damage = war.damage / max(1, war.serious_injury)
            item.survival = 1.0 / (1.0 + war.serious_injury)
        available_fields = 0
        populated_fields = 0
        for field_name in (
            "kill",
            "assist",
            "contribution",
            "damage",
            "building_damage",
            "core_damage",
            "heal",
            "serious_injury",
            "tank",
        ):
            available_fields += 1
            if getattr(war, field_name) is not None:
                populated_fields += 1
        item.data_completeness = populated_fields / available_fields if available_fields else 0.0
        item.metrics_percentiles = {
            "damage": _available_percentile(war_rows, "damage", war.damage) or 0.0,
            "kill": _available_percentile(war_rows, "kill", war.kill) or 0.0,
            "assist": _available_percentile(war_rows, "assist", war.assist) or 0.0,
            "contribution": _available_percentile(
                war_rows, "contribution", war.contribution
            )
            or 0.0,
            "heal": _available_percentile(war_rows, "heal", war.heal) or 0.0,
            "tank": _available_percentile(war_rows, "tank", war.tank) or 0.0,
            "building": _available_percentile(
                war_rows, "building_damage", war.building_damage
            )
            or 0.0,
        }
        survival_rows = [
            row for row in war_rows if row.serious_injury is not None
        ]
        survival_percentile = (
            _percentile(
                [1.0 / (1.0 + row.serious_injury) for row in survival_rows],
                item.survival,
            )
            if item.survival is not None
            else None
        )
        if item.role_bucket == "治疗":
            score_parts = [
                (_available_percentile(war_rows, "heal", war.heal), 0.55),
                (_available_percentile(war_rows, "assist", war.assist), 0.20),
                (survival_percentile, 0.15),
                (
                    _available_percentile(war_rows, "contribution", war.contribution),
                    0.10,
                ),
            ]
        elif item.role_bucket == "承伤":
            score_parts = [
                (_available_percentile(war_rows, "tank", war.tank), 0.50),
                (_available_percentile(war_rows, "assist", war.assist), 0.20),
                (survival_percentile, 0.15),
                (
                    _available_percentile(war_rows, "contribution", war.contribution),
                    0.15,
                ),
            ]
        else:
            score_parts = [
                (_available_percentile(war_rows, "damage", war.damage), 0.55),
                (_available_percentile(war_rows, "kill", war.kill), 0.20),
                (_available_percentile(war_rows, "assist", war.assist), 0.15),
                (survival_percentile, 0.10),
            ]
        item.score = _weighted_score(score_parts)
        item.percentile = item.score
        if item.data_completeness < 0.55:
            item.grade = "样本不足"
        else:
            item.grade = _grade(item.score)

    confirmed = [item for item in compared if item.attendance == "已出勤"]

    class_groups: dict[str, list[ComparedMember]] = defaultdict(list)
    for item in compared:
        class_groups[item.member.school or "未识别"].append(item)
    class_summary: list[dict[str, Any]] = []
    for school, items in class_groups.items():
        participant_items = [item for item in items if item.attendance == "已出勤"]
        class_summary.append(
            {
                "职业": school,
                "名单人数": len(items),
                "参战人数": len(participant_items),
                "参战率": (
                    len(participant_items) / len(items)
                    if roster_complete and items
                    else None
                ),
                "平均总战力": _avg(item.member.power for item in items),
                "平均对玩家伤害": _avg(
                    item.war.damage for item in participant_items if item.war
                ),
                "平均治疗": _avg(
                    item.war.heal for item in participant_items if item.war
                ),
                "平均承伤": _avg(
                    item.war.tank for item in participant_items if item.war
                ),
                "合计击败": sum(
                    (item.war.kill or 0) for item in participant_items if item.war
                ),
                "合计助攻": sum(
                    (item.war.assist or 0) for item in participant_items if item.war
                ),
            }
        )
    class_summary.sort(
        key=lambda row: (row["参战人数"], row["名单人数"]), reverse=True
    )

    quality_issues: list[dict[str, str]] = []
    if any(
        item.war is not None and item.data_completeness < 0.55 for item in compared
    ):
        quality_issues.append(
            {
                "级别": "中",
                "问题": "表现评分样本不足",
                "说明": "部分参战成员只出现在单张榜单中，综合评分缺少输出/治疗/承伤等字段；这些评分仅用于定位，不应直接作为绩效结论。",
            }
        )
    if not battle_complete:
        quality_issues.append(
            {
                "级别": "高",
                "问题": "战报数据不完整",
                "说明": "当前使用截图榜单，只包含截图可见排名；不能据此把未出现成员判定为未参战。",
            }
        )
    if not roster_complete:
        quality_issues.append(
            {
                "级别": "高",
                "问题": "成员名单不完整",
                "说明": (
                    f"识别到 {len(members)} 人"
                    + (
                        f"，界面显示共 {declared_member_total} 人"
                        if declared_member_total
                        else "，未能确认俱乐部总人数"
                    )
                    + "；未导入的成员无法参与对比。"
                ),
            }
        )
    for item in compared:
        if item.match_type == "fuzzy":
            quality_issues.append(
                {
                    "级别": "中",
                    "问题": "模糊匹配",
                    "说明": f"{item.member.name} 与战报角色按相似度匹配，请人工确认：{item.note}",
                }
            )
        if is_low_confidence(item.member, cutoff):
            quality_issues.append(
                {
                    "级别": "中",
                    "问题": "姓名置信度低于本次名单水平",
                    "说明": (
                        f"{item.member.name} 的姓名 OCR 置信度 "
                        f"{(name_confidence(item.member) or 0):.0%}，低于本次名单参考线 {cutoff:.0%}；"
                        "分数高时多半只是字距偏紧，在核对页扫一眼即可。"
                    ),
                }
            )
        conflicts = item.member.raw.get("field_conflicts") or []
        if conflicts:
            labels = "、".join(_CONFLICT_LABELS.get(field, field) for field in conflicts)
            quality_issues.append(
                {
                    "级别": "中",
                    "问题": "成员截图多帧读数不一致",
                    "说明": (
                        f"{item.member.name} 的{labels}在两次截图里读到的值不同，"
                        "已取出现次数较多的那个；如需精确统计请回成员页核对。"
                    ),
                }
            )
    for row in unmatched_war:
        quality_issues.append(
            {
                "级别": "中",
                "问题": "战报角色未匹配",
                "说明": f"{row.name}（{row.club or '未知俱乐部'}）不在当前已导入成员名单中。",
            }
        )
    duplicate_names = [
        name for name, count in Counter(match_key(member.name) for member in members).items() if count > 1
    ]
    if duplicate_names:
        quality_issues.append(
            {
                "级别": "高",
                "问题": "名单存在重名",
                "说明": f"标准化后重名：{', '.join(duplicate_names)}",
            }
        )

    participant_count = sum(1 for item in compared if item.attendance == "已出勤")
    absent_count = sum(1 for item in compared if item.status == "未参战")
    pending_count = sum(1 for item in compared if item.status.startswith("待确认"))
    attendance_absent = sum(1 for item in compared if item.attendance == "缺勤")
    attendance_pending = sum(1 for item in compared if item.attendance == "待核对")
    overview = {
        "俱乐部": club,
        "周期": week,
        "报表日期": report_date,
        "名单已导入人数": len(members),
        "俱乐部界面总人数": declared_member_total,
        "战报角色数": len(war_rows),
        "已匹配参战人数": participant_count,
        "已确认未参战人数": absent_count,
        "待确认人数": pending_count,
        "已出勤人数": participant_count,
        "缺勤人数": attendance_absent,
        "待核对人数": attendance_pending,
        "出勤率": (
            participant_count / len(members) if roster_complete and members else None
        ),
        "战报外角色数": len(unmatched_war),
        "名单参战率": (
            participant_count / len(members) if roster_complete and members else None
        ),
        "平均综合评分": _avg(item.score for item in confirmed),
        "平均总战力": _avg(item.member.power for item in compared),
        "总击败": sum(item.war.kill or 0 for item in confirmed if item.war),
        "总助攻": sum(item.war.assist or 0 for item in confirmed if item.war),
        "总对玩家伤害": sum(
            item.war.damage or 0 for item in confirmed if item.war
        ),
        "总治疗": sum(item.war.heal or 0 for item in confirmed if item.war),
        "总承伤": sum(item.war.tank or 0 for item in confirmed if item.war),
        "战报完整": battle_complete,
        "名单完整": roster_complete,
        "战报人工确认": battle_assumed,
        "名单人工确认": roster_assumed,
        "完整抓取判定出勤": full_attendance_scan,
    }
    compared.sort(
        key=lambda item: (
            {"已出勤": 0, "待核对": 1, "缺勤": 2}.get(item.attendance, 3),
            -(item.score if item.score is not None else -1),
            -(item.member.power or 0),
            item.member.seq or 999999,
        )
    )
    return Analysis(
        club=club,
        week=week,
        report_date=report_date,
        members=members,
        war_rows=war_rows,
        compared=compared,
        unmatched_war=unmatched_war,
        battle_complete=battle_complete,
        roster_complete=roster_complete,
        declared_member_total=declared_member_total,
        class_summary=class_summary,
        overview=overview,
        quality_issues=quality_issues,
        source_notes=list(source_notes),
        battle_assumed=battle_assumed,
        roster_assumed=roster_assumed,
    )


def _avg(values: Iterable[float | int | None]) -> float | None:
    cleaned = [float(value) for value in values if value is not None]
    return mean(cleaned) if cleaned else None
