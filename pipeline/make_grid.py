"""Tile candidate images into a labelled comparison sheet.

Usage:
    python make_grid.py OUT.png IMG... [--cols 4] [--labels LABEL...]

    python make_grid.py preview/theme.png candidates/a.png candidates/b.png \
        candidates/c.png candidates/d.png --cols 4 \
        --labels "A 缝补玩偶" "B 水族馆" "C 雨夜车站" "D 定稿"

Labels default to the file stem. Run it from the task directory so the relative
paths resolve; the output path may be anywhere.
"""

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

Image.MAX_IMAGE_PIXELS = None
FONT_CANDIDATES = [
    r"C:\Windows\Fonts\SourceHanSansJP-Bold.otf",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\arialbd.ttf",
]


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("images", nargs="+")
    ap.add_argument("--cols", type=int, default=4)
    ap.add_argument("--labels", nargs="*", default=None,
                    help="optional labels, same order as images")
    args = ap.parse_args()

    if args.labels and len(args.labels) != len(args.images):
        raise SystemExit("--labels must match the image count")

    tiles = []
    for i, item in enumerate(args.images):
        path = Path(item)
        label = args.labels[i] if args.labels else path.stem
        tiles.append((label, Image.open(path).convert("RGB")))

    pad, label_h = 16, 48
    cols = max(1, args.cols)
    tw = max(t[1].width for t in tiles)
    th = max(t[1].height for t in tiles)
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new(
        "RGB",
        (pad * (cols + 1) + tw * cols, pad * (rows + 1) + (th + label_h) * rows),
        (22, 24, 32),
    )
    d = ImageDraw.Draw(sheet)
    font = load_font(30)

    for i, (label, img) in enumerate(tiles):
        col, row = i % cols, i // cols
        x = pad + col * (tw + pad)
        y = pad + row * (th + label_h + pad)
        d.text((x + 6, y + 8), label, font=font, fill=(255, 255, 255))
        sheet.paste(img, (x, y + label_h))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, format="PNG", optimize=True)
    print(f"{out} {sheet.size[0]}x{sheet.size[1]} {out.stat().st_size} bytes")


if __name__ == "__main__":
    main()
