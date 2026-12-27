from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Member:
    name: str
    seq: int | None = None
    server: str = ""
    role: str = ""
    certified: str = ""
    level: int | None = None
    school: str = ""
    power: int | None = None
    joined_raw: str = ""
    joined_days: int | None = None
    last_online: str = ""
    source: str = ""
    confidence: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class WarRow:
    name: str
    school: str = ""
    club: str = ""
    kill: int | None = None
    assist: int | None = None
    contribution: int | None = None
    damage: int | None = None
    armor_break: int | None = None
    building_damage: int | None = None
    core_damage: int | None = None
    tower_break: int | None = None
    heal: int | None = None
    serious_injury: int | None = None
    tank: int | None = None
    revive: int | None = None
    resource: int | None = None
    fire_bone: int | None = None
    rank_strategy: int | None = None
    rank_output: int | None = None
    rank_heal: int | None = None
    source: str = ""
    confidence: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedTable:
    kind: str
    rows: list[dict[str, Any]]
    source: str
    mode: str = ""
    online_count: int | None = None
    declared_total: int | None = None
    capacity: int | None = None
    confidence: float | None = None
    warnings: list[str] = field(default_factory=list)
    raw_text: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class MatchResult:
    member: Member | None
    war: WarRow | None
    match_type: str = "unmatched"
    score: float = 0.0
    note: str = ""
