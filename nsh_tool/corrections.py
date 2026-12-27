from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from .normalize import clean_text


@dataclass
class CorrectionBook:
    values: dict[tuple[str, str, int, str], str] = field(default_factory=dict)

    def get(self, kind: str, image: str, row: int, column: str) -> str | None:
        for key in (
            (kind, Path(image).name, row, column),
            (kind, "*", row, column),
            ("*", Path(image).name, row, column),
            ("*", "*", row, column),
        ):
            if key in self.values:
                return self.values[key]
        return None

    @classmethod
    def from_csv(cls, path: Path | None) -> "CorrectionBook":
        book = cls()
        if not path:
            return book
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            for item in csv.DictReader(handle):
                kind = clean_text(item.get("kind", "*")) or "*"
                image = clean_text(item.get("image", "*")) or "*"
                row_text = clean_text(item.get("row", ""))
                column = clean_text(item.get("column", ""))
                value = clean_text(item.get("value", ""))
                if not row_text or not column:
                    continue
                try:
                    row = int(row_text)
                except ValueError:
                    continue
                book.values[(kind, image, row, column)] = value
        return book


def load_name_aliases(path: Path | None) -> dict[str, str]:
    if not path:
        return {}
    aliases: dict[str, str] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for item in csv.DictReader(handle):
            alias = clean_text(item.get("alias") or item.get("源名称") or "")
            target = clean_text(item.get("target") or item.get("标准名称") or "")
            if alias and target:
                aliases[alias] = target
    return aliases
