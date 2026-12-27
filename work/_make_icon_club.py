"""把俱乐部徽章截图裁成圆形图标，生成多尺寸 app.ico。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
    r"C:\Users\小王某某\AppData\Local\Temp\codex-clipboard-87720aee-a582-43ef-a850-683d46b2ecc8.png"
)
SIZES = (256, 128, 64, 48, 32, 16)
CANVAS = 1024


def find_badge_box(image: Image.Image, ring: int = 6) -> tuple[int, int, int, int]:
    """黑色圆盘 + 外圈金色描边 = 徽章。用亮度找黑盘，再外扩一圈描边。"""
    array = np.asarray(image.convert("RGB")).astype(int)
    luminance = array.max(axis=2) * 0.7 + array.min(axis=2) * 0.3
    ys, xs = np.nonzero(luminance < 60)
    if xs.size == 0:
        raise SystemExit("没找到黑色圆盘，检查输入图")
    left, right = int(xs.min()) - ring, int(xs.max()) + ring
    top, bottom = int(ys.min()) - ring, int(ys.max()) + ring
    # 用外接正方形保证圆形不被压扁
    cx, cy = (left + right) / 2, (top + bottom) / 2
    side = max(right - left, bottom - top)
    return (
        int(round(cx - side / 2)),
        int(round(cy - side / 2)),
        int(round(cx + side / 2)),
        int(round(cy + side / 2)),
    )


def main() -> int:
    source = Image.open(SRC).convert("RGB")
    box = find_badge_box(source)
    print("badge box", box)
    badge = source.crop(box)
    print("crop", badge.size)

    big = badge.resize((CANVAS, CANVAS), Image.LANCZOS)
    big = big.filter(ImageFilter.UnsharpMask(radius=2.2, percent=115, threshold=2))

    # 圆形蒙版：外圈留 1px 羽化，四角透明，桌面上不会出现方形底
    # 稍微内缩，把截图里描边外侧那一两像素背景色裁掉，避免图标出现脏边
    inset = int(CANVAS * 0.008)
    mask = Image.new("L", (CANVAS * 4, CANVAS * 4), 0)
    ImageDraw.Draw(mask).ellipse(
        (inset * 4, inset * 4, CANVAS * 4 - 1 - inset * 4, CANVAS * 4 - 1 - inset * 4),
        fill=255,
    )
    mask = mask.resize((CANVAS, CANVAS), Image.LANCZOS)

    out = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    out.paste(big, (0, 0), mask)

    preview = ROOT / "work" / "app_preview.png"
    out.resize((256, 256), Image.LANCZOS).save(preview)
    ico = ROOT / "work" / "app.ico"
    out.save(ico, format="ICO", sizes=[(s, s) for s in SIZES])
    print("wrote", ico, ico.stat().st_size, "bytes; preview", preview)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
