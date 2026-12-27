from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, median
from typing import Any

import numpy as np

from .corrections import CorrectionBook
from .models import ParsedTable
from .normalize import (
    clean_text,
    display_name,
    normalize_school,
    parse_days_ago,
    parse_int,
)


@dataclass
class OcrToken:
    text: str
    score: float
    x: float
    y: float
    width: float
    height: float

    @property
    def cx(self) -> float:
        return self.x + self.width / 2

    @property
    def cy(self) -> float:
        return self.y + self.height / 2

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "score": round(self.score, 4),
            "x": round(self.x, 1),
            "y": round(self.y, 1),
            "width": round(self.width, 1),
            "height": round(self.height, 1),
        }


MEMBER_COLUMNS = {
    "seq": ("序号", "排名"),
    "name": ("成员", "角色", "玩家"),
    "server": ("服务器",),
    "role": ("职位", "职务"),
    "certified": ("认证",),
    "level": ("等级",),
    "school": ("全部", "流派", "职业", "门派"),
    "power": ("总战力", "战力"),
    "joined": ("加入时间",),
    "online": ("上次在线", "在线"),
}

MEMBER_RATIOS = {
    "seq": 0.161,
    "name": 0.253,
    "server": 0.366,
    "role": 0.440,
    "certified": 0.524,
    "level": 0.609,
    "school": 0.682,
    "power": 0.759,
    "joined": 0.843,
    "online": 0.929,
}

BATTLE_BASE_COLUMNS = {
    "rank": ("排名", "名次"),
    "name": ("角色", "玩家", "成员"),
    "school": ("流派", "职业", "门派"),
    "club": ("俱乐部", "帮会", "帮派"),
}

BATTLE_MODE_COLUMNS = {
    "strategy": {
        "kill": ("击败", "击杀"),
        "assist": ("助攻",),
        "contribution": ("总贡献", "贡献"),
    },
    "output": {
        "damage": ("对玩家伤害", "人伤"),
        "building_damage": ("对建筑伤害", "塔伤", "建筑伤害"),
        "core_damage": ("摧毁核心", "核心"),
    },
    "healing": {
        "heal": ("治疗",),
        "serious_injury": ("重伤", "死亡"),
        "tank": ("承伤", "承受伤害"),
    },
}

BATTLE_RATIOS = {
    "rank": 0.083,
    "name": 0.235,
    "school": 0.385,
    "club": 0.540,
    "stat1": 0.692,
    "stat2": 0.810,
    "stat3": 0.923,
}

NUMERIC_BATTLE_FIELDS = {
    "kill",
    "assist",
    "contribution",
    "damage",
    "building_damage",
    "core_damage",
    "heal",
    "serious_injury",
    "tank",
}


def _load_ocr_class():
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:
        raise RuntimeError(
            "缺少 OCR 依赖。请运行：python -m pip install -r requirements.txt"
        ) from exc
    return RapidOCR


_ENGINE = None
_V6_ENGINE = None
# 诊断用：记录上一次识别实际用的是哪套引擎，以及 v6 为什么没跑成。
LAST_ENGINE = "未开始"
LAST_V6_ERROR = ""
# 命中磁盘缓存（同一张图识别过）的次数，用来量化“同屏重复帧”省下的时间。
OCR_CACHE_HITS = 0


def get_ocr_engine():
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = _load_ocr_class()()
    return _ENGINE


def get_v6_engine():
    global _V6_ENGINE
    if _V6_ENGINE is None:
        from rapidocr import RapidOCR

        _V6_ENGINE = RapidOCR(params={"Global.log_level": "error"})
    return _V6_ENGINE


def _cache_path(image: Path, cache_dir: Path | None) -> Path | None:
    if not cache_dir:
        return None
    digest = hashlib.sha1(image.read_bytes()).hexdigest()
    return cache_dir / f"{digest}_v6.json"


def _source_label(path: Path) -> str:
    if path.parent.parent.name == "scan_frames":
        return f"{path.parent.name}/{path.name}"
    return path.name


def run_ocr(image: Path, cache_dir: Path | None = None) -> list[OcrToken]:
    global LAST_ENGINE, LAST_V6_ERROR, OCR_CACHE_HITS
    image = image.resolve()
    cache = _cache_path(image, cache_dir)
    if cache and cache.exists():
        OCR_CACHE_HITS += 1
        data = json.loads(cache.read_text(encoding="utf-8"))
        return [OcrToken(**item) for item in data]

    tokens: list[OcrToken] = []
    used_v6 = False
    try:
        from PIL import Image

        with Image.open(image) as source:
            pixels = np.array(source.convert("RGB"))[:, :, ::-1]
        output = get_v6_engine()(pixels)
        boxes = output.boxes if output.boxes is not None else []
        texts = output.txts if output.txts is not None else []
        scores = output.scores if output.scores is not None else []
        for box, text, score in zip(boxes, texts, scores):
            xs = [float(point[0]) for point in box]
            ys = [float(point[1]) for point in box]
            tokens.append(
                OcrToken(
                    text=clean_text(text),
                    score=float(score),
                    x=min(xs),
                    y=min(ys),
                    width=max(xs) - min(xs),
                    height=max(ys) - min(ys),
                )
            )
        if not tokens:
            raise RuntimeError("PP-OCRv6 未返回文字")
        used_v6 = True
    except Exception as exc:
        LAST_V6_ERROR = f"{type(exc).__name__}: {exc}"
        LAST_ENGINE = "rapidocr_onnxruntime-v3"
        result, _ = get_ocr_engine()(str(image))
        for box, text, score in result or []:
            xs = [float(point[0]) for point in box]
            ys = [float(point[1]) for point in box]
            tokens.append(
                OcrToken(
                    text=clean_text(text),
                    score=float(score),
                    x=min(xs),
                    y=min(ys),
                    width=max(xs) - min(xs),
                    height=max(ys) - min(ys),
                )
            )
    if used_v6:
        LAST_ENGINE = "rapidocr-v6"
        LAST_V6_ERROR = ""
    if cache and used_v6:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(
            json.dumps([token.to_dict() for token in tokens], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return tokens


def _normalized_header(text: str) -> str:
    return re.sub(r"[^\u3400-\u9fff0-9a-zA-Z]", "", clean_text(text))


# 表头右侧的排序箭头常被读成“化/火/八”之类，允许 1~2 个这样的尾巴。
_HEADER_NOISE = set("化火八人个次第名号项度数量率值↕⇅▲▼△▽")


def _header_matches(text: str, aliases: tuple[str, ...]) -> bool:
    """表头必须整词匹配，不能做子串命中。

    否则“对玩家伤害”会因为含“玩家”被当成角色列，整榜名字都会串到伤害列上。
    """
    normalized = _normalized_header(text)
    if not normalized:
        return False
    for alias in aliases:
        if normalized == alias:
            return True
        if normalized.startswith(alias):
            tail = normalized[len(alias) :]
            if 0 < len(tail) <= 2 and all(char in _HEADER_NOISE for char in tail):
                return True
        # OCR 少读一两个字：只允许末尾缺 1 个字，且剩余至少 2 个字，避免“角”命中“角色”。
        if alias.startswith(normalized) and len(normalized) >= 2 and len(alias) - len(normalized) <= 1:
            return True
    return False


def _cluster_by_y(tokens: list[OcrToken], tolerance: float) -> list[list[OcrToken]]:
    if not tokens:
        return []
    ordered = sorted(tokens, key=lambda token: token.cy)
    clusters: list[list[OcrToken]] = [[ordered[0]]]
    for token in ordered[1:]:
        if abs(token.cy - median(item.cy for item in clusters[-1])) <= tolerance:
            clusters[-1].append(token)
        else:
            clusters.append([token])
    return clusters


def _best_header(
    tokens: list[OcrToken],
    columns: dict[str, tuple[str, ...]],
) -> tuple[float, dict[str, OcrToken]]:
    candidates: list[tuple[float, dict[str, OcrToken]]] = []
    for cluster in _cluster_by_y(tokens, 30):
        assigned: dict[str, OcrToken] = {}
        for token in cluster:
            for field, aliases in columns.items():
                if field not in assigned and _header_matches(token.text, aliases):
                    assigned[field] = token
                    break
        if assigned:
            candidates.append((float(len(assigned)), assigned))
    if not candidates:
        return 0.0, {}
    candidates.sort(key=lambda item: (item[0], -median(token.cy for token in item[1].values())), reverse=True)
    return candidates[0]


def _detect_mode(tokens: list[OcrToken]) -> str:
    text = " ".join(token.text for token in tokens)
    normalized = _normalized_header(text)
    if "上次在线" in normalized or "总战力" in normalized:
        return "member"
    if "对玩家伤害" in normalized or "对建筑伤害" in normalized:
        return "output"
    if "总贡献" in normalized or ("击败" in normalized and "助攻" in normalized):
        return "strategy"
    if "承伤" in normalized and ("治疗" in normalized or "重伤" in normalized):
        return "healing"
    return "unknown"


def _member_counts(tokens: list[OcrToken]) -> tuple[int | None, int | None, int | None]:
    text = " ".join(token.text for token in tokens)
    match = re.search(
        r"成员\s*[：:]\s*(\d+)\s*/\s*(\d+)\s*/\s*(\d+)", text
    )
    if not match and "成员" in text:
        # OCR 有时把“成员：”和数字分成两个框，或数字之间再插入空格。
        match = re.search(r"(\d+)\s*/\s*(\d+)\s*/\s*(\d+)", text)
    if match:
        # 成员页格式：在线人数 / 当前成员总数 / 容量上限。
        return int(match.group(1)), int(match.group(2)), int(match.group(3))
    return None, None, None


def _table_bounds(
    tokens: list[OcrToken],
    header_top: float,
    image_height: int,
) -> tuple[float, float]:
    footer_markers = ("玩家名字七个字", "俱乐部名七个字", "成员：", "成员:")
    footer_patterns = (
        re.compile(r"仅显示在线成员"),
    )
    footer_y = image_height - 5
    for token in tokens:
        if token.cy <= header_top:
            continue
        counts_like_footer = (
            token.cy >= image_height * 0.70 and _looks_like_counts(token.text)
        )
        if (
            counts_like_footer
            or any(marker in token.text for marker in footer_markers)
            or any(pattern.search(token.text) for pattern in footer_patterns)
        ):
            footer_y = min(footer_y, token.y - 8)
    return header_top, max(header_top, footer_y)


def _looks_like_counts(text: str) -> bool:
    """只接受“在线/成员/容量”这种合法数字，避免把 2026/12/23 当页脚。"""
    match = re.search(r"(\d+)\s*/\s*(\d+)\s*/\s*(\d+)", text)
    if not match:
        return False
    online, declared, capacity = (int(item) for item in match.groups())
    return 0 < online <= declared <= capacity <= 300


def _columns_from_header(
    header: dict[str, OcrToken],
    ratios: dict[str, float],
    image_width: int,
) -> dict[str, float]:
    return {
        field: header[field].cx if field in header else image_width * ratio
        for field, ratio in ratios.items()
    }


def _row_clusters(
    tokens: list[OcrToken],
    top: float,
    bottom: float,
) -> list[list[OcrToken]]:
    eligible = [token for token in tokens if top < token.cy < bottom]
    if not eligible:
        return []
    height = median(token.height for token in eligible)
    return _cluster_by_y(eligible, max(18.0, height * 0.55))


def _assign_cells(
    row_tokens: list[OcrToken],
    columns: dict[str, float],
) -> dict[str, str]:
    cells: dict[str, list[OcrToken]] = {field: [] for field in columns}
    for token in row_tokens:
        field = min(columns, key=lambda item: abs(token.cx - columns[item]))
        cells[field].append(token)
    result: dict[str, str] = {}
    for field, items in cells.items():
        if not items:
            result[field] = ""
            continue
        items.sort(key=lambda token: token.x)
        result[field] = clean_text(" ".join(item.text for item in items))
    return result


def _cell_image(image, box: tuple[float, float, float, float]):
    """裁出单元格，紧贴文字并转成“白底黑字”，显著提升单个数字识别率。"""
    from PIL import Image, ImageOps

    left, top, right, bottom = box
    crop = image.crop(
        (
            max(0, int(left)),
            max(0, int(top)),
            min(image.width, int(right)),
            min(image.height, int(bottom)),
        )
    ).convert("RGB")
    gray = np.array(ImageOps.grayscale(crop))
    if not gray.size:
        return None
    threshold = max(145, int(np.percentile(gray, 95)))
    mask = gray >= threshold
    y_coords, x_coords = np.where(mask)
    if len(x_coords):
        x0, x1 = int(x_coords.min()), int(x_coords.max())
        y0, y1 = int(y_coords.min()), int(y_coords.max())
        if (x1 - x0) < crop.width * 0.94 and (y1 - y0) < crop.height * 0.94:
            crop = crop.crop(
                (
                    max(0, x0 - 3),
                    max(0, y0 - 3),
                    min(crop.width, x1 + 4),
                    min(crop.height, y1 + 4),
                )
            )
    gray_image = ImageOps.grayscale(crop)
    scale = max(2, min(5, int(60 / max(1, gray_image.height))))
    gray_image = gray_image.resize(
        (max(1, gray_image.width * scale), max(1, gray_image.height * scale)),
        Image.Resampling.LANCZOS,
    )
    gray_image = ImageOps.invert(gray_image)
    canvas = Image.new("L", (gray_image.width + 36, gray_image.height + 18), 255)
    canvas.paste(gray_image, (18, 9))
    return np.array(canvas.convert("RGB"))[:, :, ::-1]


def _recognize_missing_cells(
    image_path: Path,
    clusters: list[list[OcrToken]],
    columns: dict[str, float],
    cells_by_row: list[dict[str, str]],
    fields: list[str],
    force_fields: set[str] | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """对主 OCR 漏掉的单元格做直接识别，绕过文字检测器对小数字的漏检。"""
    force_fields = force_fields or set()
    try:
        from PIL import Image
    except ImportError:
        return cells_by_row, []

    centers = sorted(columns.items(), key=lambda item: item[1])
    bounds: dict[str, tuple[float, float]] = {}
    for index, (field, center) in enumerate(centers):
        left = (centers[index - 1][1] + center) / 2 if index else max(0, center - 100)
        right = (
            (center + centers[index + 1][1]) / 2
            if index + 1 < len(centers)
            else center + 100
        )
        bounds[field] = (left, right)

    tasks: list[tuple[int, str, tuple[float, float, float, float]]] = []
    for row_index, (cluster, cells) in enumerate(zip(clusters, cells_by_row)):
        if not cluster:
            continue
        center_y = median(token.cy for token in cluster)
        row_height = max(34.0, median(token.height for token in cluster))
        for field in fields:
            if cells.get(field) and field not in force_fields:
                continue
            left, right = bounds[field]
            tasks.append(
                (
                    row_index,
                    field,
                    (left + 5, center_y - row_height * 0.68, right - 5, center_y + row_height * 0.68),
                )
            )
    if not tasks:
        return cells_by_row, []

    with Image.open(image_path) as source_image:
        image = source_image.convert("RGB")
        images = [_cell_image(image, task[2]) for task in tasks]
    valid = [(task, image) for task, image in zip(tasks, images) if image is not None]
    if not valid:
        return cells_by_row, []
    results, _ = get_ocr_engine().text_recognizer([item[1] for item in valid])
    audit: list[dict[str, Any]] = []
    for (task, _), (text, score) in zip(valid, results):
        row_index, field, _ = task
        text = clean_text(text)
        if field in force_fields:
            # PP-OCRv6 对重复数字（如 99）偶发误读；数字列用旧引擎复核。
            value = parse_int(text)
            # 等级通常是重复数字（99），v6 小模型容易把 99 读成 66；
            # v3 对这一列的单个数字更稳，阈值取 0.40，仍可挡住明显乱码。
            if value is not None and 1 <= value <= 200 and float(score) >= 0.40:
                cells_by_row[row_index][field] = str(value)
                cells_by_row[row_index].setdefault("cell_confidence", {})[field] = round(
                    float(score), 4
                )
            continue
        if text and float(score) >= 0.35:
            if field == "name" and not re.search(r"[\u3400-\u9fff]", text):
                continue
            cells_by_row[row_index][field] = text
            cells_by_row[row_index].setdefault("cell_confidence", {})[field] = round(
                float(score), 4
            )
            audit.append(
                {"row": row_index + 1, "field": field, "text": text, "score": round(float(score), 4)}
            )
    return cells_by_row, audit


def _looks_like_footer(cells: dict[str, str]) -> bool:
    joined = " ".join(value for value in cells.values() if isinstance(value, str))
    if any(
        marker in joined
        for marker in (
            "玩家名字七个字",
            "俱乐部名七个字",
            "仅显示在线成员",
            "成员：",
            "成员:",
        )
    ):
        return True
    rank = clean_text(cells.get("rank", "") or cells.get("seq", ""))
    return rank in {"00", "0000"} and not clean_text(cells.get("name", ""))


def _repair_row_sequences(rows: list[dict[str, Any]]) -> int:
    """用前后行的连续性纠正个位数误读（例如 80 被读成 8、90 读成 6）。"""
    repaired = 0
    if len(rows) >= 2:
        first = rows[0].get("seq")
        second = rows[1].get("seq")
        if (
            isinstance(first, int)
            and isinstance(second, int)
            and first < 10
            and second >= 10
            and second - first != 1
        ):
            rows[0]["seq"] = second - 1
            rows[0]["seq_repaired"] = True
            repaired += 1
    for index in range(1, len(rows)):
        previous = rows[index - 1].get("seq")
        current = rows[index].get("seq")
        if not isinstance(previous, int) or not isinstance(current, int):
            continue
        expected = previous + 1
        if current == expected:
            continue
        following = rows[index + 1].get("seq") if index + 1 < len(rows) else None
        strictly_next = following == expected + 1
        # 80→8、90→6 这类“只读到个位”的误读：两位数被读成一位数。
        truncated = current < 10 and expected >= 10
        if strictly_next or truncated:
            rows[index]["seq"] = expected
            rows[index]["seq_repaired"] = True
            repaired += 1
    return repaired


def _repair_rank_sequences(rows: list[dict[str, Any]]) -> int:
    """修复榜单排名的明显误读（例如 25 被读成 10）。

    只有“下一行正好等于修正值 +1”时才改，绝不按前后差多少硬补，
    否则页面底部固定的“本人排名”行（例如 51）会被改写成 70。
    """
    repaired = 0
    for index in range(1, len(rows)):
        previous = rows[index - 1].get("rank")
        current = rows[index].get("rank")
        if not isinstance(previous, int) or not isinstance(current, int):
            continue
        expected = previous + 1
        if current == expected or current == previous:
            continue
        following = rows[index + 1].get("rank") if index + 1 < len(rows) else None
        next_confirms = following == expected + 1 and abs(current - expected) >= 2
        if next_confirms:
            rows[index]["rank"] = expected
            rows[index]["rank_repaired"] = True
            repaired += 1
    return repaired


def _probable_data_row(cluster: list[OcrToken], columns: dict[str, float]) -> bool:
    if len(cluster) < 2:
        return False
    assigned: set[str] = set()
    for token in cluster:
        field = min(columns, key=lambda item: abs(token.cx - columns[item]))
        if abs(token.cx - columns[field]) <= 170:
            assigned.add(field)
    # 只要求“姓名 + 至少一列”，否则偶尔只有两个 OCR 框的行会被整行丢弃。
    return "name" in assigned and len(assigned) >= 2


def _apply_corrections(
    parsed: dict[str, Any],
    corrections: CorrectionBook,
    kind: str,
    source: str,
    row_number: int,
) -> dict[str, Any]:
    for field in list(parsed):
        value = corrections.get(kind, source, row_number, field)
        if value is not None:
            parsed[field] = value
    return parsed


def parse_member_screenshot(
    path: Path,
    *,
    cache_dir: Path | None = None,
    corrections: CorrectionBook | None = None,
) -> ParsedTable:
    tokens = run_ocr(path, cache_dir)
    mode = _detect_mode(tokens)
    score, header = _best_header(tokens, MEMBER_COLUMNS)
    warnings: list[str] = []
    if mode != "member" or score < 5:
        return ParsedTable(
            kind="member",
            rows=[],
            source=_source_label(path),
            mode=mode,
            warnings=["未识别为成员管理截图（至少需要总战力、加入时间、上次在线等表头）"],
            raw_text=[token.to_dict() for token in tokens],
        )

    from PIL import Image

    with Image.open(path) as image:
        image_width, image_height = image.size
    columns = _columns_from_header(header, MEMBER_RATIOS, image_width)
    header_top = max(token.y + token.height for token in header.values())
    _, bottom = _table_bounds(tokens, header_top, image_height)
    clusters = [
        cluster
        for cluster in _row_clusters(tokens, header_top, bottom)
        if _probable_data_row(cluster, columns)
    ]
    corrections = corrections or CorrectionBook()
    rows: list[dict[str, Any]] = []
    raw_cells = [_assign_cells(cluster, columns) for cluster in clusters]
    raw_cells, supplemental = _recognize_missing_cells(
        path,
        clusters,
        columns,
        raw_cells,
        [
            "seq",
            "name",
            "server",
            "role",
            "certified",
            "level",
            "school",
            "power",
            "joined",
            "online",
        ],
        force_fields={"level"},
    )

    expected_seq: int | None = None
    for cluster, cells in zip(clusters, raw_cells):
        if _looks_like_footer(cells):
            continue
        parsed_seq = parse_int(cells.get("seq"))
        seq_inferred = parsed_seq is None or parsed_seq <= 0
        row_number = (
            (expected_seq if expected_seq is not None else 1)
            if seq_inferred
            else parsed_seq
        )
        cells["seq"] = row_number
        cells["seq_inferred"] = seq_inferred
        expected_seq = row_number + 1
        cells = _apply_corrections(cells, corrections, "member", path.name, row_number)
        cells["y"] = round(mean(token.cy for token in cluster), 1)
        cells["name"] = display_name(cells.get("name", ""))
        if not cells["name"]:
            warnings.append(f"第 {row_number} 行角色名未识别")
            continue
        for field in ("seq", "level", "power"):
            cells[field] = parse_int(cells.get(field))
        cells["joined_days"] = parse_days_ago(cells.get("joined"))
        cells["school"] = normalize_school(cells.get("school"))
        cells["confidence"] = round(mean(token.score for token in cluster), 4)
        cells["source"] = path.name
        rows.append(cells)

    repaired = _repair_row_sequences(rows)
    if repaired:
        warnings.append(f"修正 {repaired} 行序号误读")

    return ParsedTable(
        kind="member",
        rows=rows,
        source=_source_label(path),
        mode="member",
        online_count=_member_counts(tokens)[0],
        declared_total=_member_counts(tokens)[1],
        capacity=_member_counts(tokens)[2],
        confidence=round(mean(row["confidence"] for row in rows), 4) if rows else 0.0,
        warnings=warnings
        + (
            [f"补充单元格识别 {len(supplemental)} 个"]
            if supplemental
            else []
        ),
        raw_text=[token.to_dict() for token in tokens],
    )


def parse_battle_screenshot(
    path: Path,
    *,
    cache_dir: Path | None = None,
    corrections: CorrectionBook | None = None,
) -> ParsedTable:
    tokens = run_ocr(path, cache_dir)
    mode = _detect_mode(tokens)
    warnings: list[str] = []
    if mode in {"member", "unknown"}:
        return ParsedTable(
            kind="battle",
            rows=[],
            source=_source_label(path),
            mode=mode,
            warnings=["未识别为战报榜单截图（需要总贡献、对玩家伤害或治疗/承伤表头）"],
            raw_text=[token.to_dict() for token in tokens],
        )

    columns_spec = {**BATTLE_BASE_COLUMNS, **BATTLE_MODE_COLUMNS[mode]}
    score, header = _best_header(tokens, columns_spec)
    if score < 4:
        return ParsedTable(
            kind="battle",
            rows=[],
            source=_source_label(path),
            mode=mode,
            warnings=["战报表头识别不足，请换一张完整、清晰、未打开下拉菜单的截图"],
            raw_text=[token.to_dict() for token in tokens],
        )

    from PIL import Image

    with Image.open(path) as image:
        image_width, image_height = image.size
    stat_fields = list(BATTLE_MODE_COLUMNS[mode])
    ratios = dict(BATTLE_RATIOS)
    ratios["stat1"] = 0.692
    ratios["stat2"] = 0.810
    ratios["stat3"] = 0.923
    for index, field in enumerate(stat_fields, start=1):
        if field in header:
            ratios[f"stat{index}"] = 0.0
    base_columns = _columns_from_header(header, BATTLE_RATIOS, image_width)
    columns = {
        "rank": base_columns["rank"],
        "name": base_columns["name"],
        "school": base_columns["school"],
        "club": base_columns["club"],
    }
    for index, field in enumerate(stat_fields, start=1):
        header_field = field if field in header else f"stat{index}"
        columns[field] = (
            header[field].cx if field in header else base_columns[f"stat{index}"]
        )

    header_top = max(token.y + token.height for token in header.values())
    _, bottom = _table_bounds(tokens, header_top, image_height)
    # 榜单可视区域下面还有一条固定的“本人排名”悬浮栏（例：安多尼拉鸡 51 铁衣），
    # 它不是榜内数据。一屏 7 行只到 0.74H，这条栏固定在 0.795H，
    # 所以先用 0.78H 切掉；扫描阶段还会按“每帧都出现”的固定行再兜一层。
    row_bottom = min(bottom, image_height * 0.78)
    clusters = [
        cluster
        for cluster in _row_clusters(tokens, header_top, row_bottom)
        if _probable_data_row(cluster, columns)
    ]
    corrections = corrections or CorrectionBook()
    rows: list[dict[str, Any]] = []
    raw_cells = [_assign_cells(cluster, columns) for cluster in clusters]
    raw_cells, supplemental = _recognize_missing_cells(
        path,
        clusters,
        columns,
        raw_cells,
        list(columns),
    )

    # 拖动过程中最上面那一行常被视口切掉一半，OCR 会把“夜卜”读成“仪下”这种错名。
    centers = [mean(token.cy for token in cluster) for cluster in clusters]
    gaps = [
        centers[index + 1] - centers[index]
        for index in range(len(centers) - 1)
        if centers[index + 1] > centers[index]
    ]
    pitch = median(gaps) if gaps else 90.0
    clipped_limit = header_top + pitch * 0.5

    for center, cluster, cells in zip(centers, clusters, raw_cells):
        if _looks_like_footer(cells):
            continue
        cells["y"] = round(mean(token.cy for token in cluster), 1)
        if center < clipped_limit:
            cells["clipped"] = True
        parsed_rank = parse_int(cells.get("rank"))
        rank_inferred = parsed_rank is None or parsed_rank <= 0
        # 读不到排名就留空，绝不按 1、2、3 补号：补号会把滑动中的残帧变成假数据。
        cells["rank"] = None if rank_inferred else parsed_rank
        cells["rank_inferred"] = rank_inferred
        cells = _apply_corrections(
            cells, corrections, "battle", path.name, parsed_rank or 0
        )
        cells["name"] = display_name(cells.get("name", ""))
        if not cells["name"]:
            warnings.append(f"第 {parsed_rank if parsed_rank else '?'} 名角色名未识别")
            continue
        for field in NUMERIC_BATTLE_FIELDS:
            if field in cells:
                cells[field] = parse_int(cells[field])
        cells["school"] = normalize_school(cells.get("school"))
        cells["confidence"] = round(mean(token.score for token in cluster), 4)
        cells["source"] = path.name
        cells["mode"] = mode
        rows.append(cells)

    repaired = _repair_rank_sequences(rows)
    if repaired:
        warnings.append(f"修正 {repaired} 行排名误读")

    return ParsedTable(
        kind="battle",
        rows=rows,
        source=_source_label(path),
        mode=mode,
        confidence=round(mean(row["confidence"] for row in rows), 4) if rows else 0.0,
        warnings=warnings
        + (
            [f"补充单元格识别 {len(supplemental)} 个"]
            if supplemental
            else []
        ),
        raw_text=[token.to_dict() for token in tokens],
    )
