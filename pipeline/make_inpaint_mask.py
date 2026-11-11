"""Build a rectangular inpaint mask for use with LoadImageMask + VAEEncodeForInpaint.

Usage:
    python make_inpaint_mask.py SRC.png MASK_OUT.png --size 832x1216 --box 24,470,208,700 [--box ...]

Why boxes and not a painted mask: this is for the "rough region" case — the human (or
the agent) only knows approximately where the repaint should happen, and the mask just
has to cover it. Use human_canvas when the region actually needs hand precision.

Pitfall this script exists to document: a *narrow strip* mask inpaints badly — the model
fills it with flat wrong colour (measured: 92–184 px side strips became hard white
blocks). Give the mask a whole limb plus neighbouring cloth, or re-render the frame
instead of inpainting.
"""

import argparse
from pathlib import Path

from PIL import Image

W, H = 832, 1216


def parse_size(text: str) -> tuple[int, int]:
    w, _, h = text.partition("x")
    return int(w), int(h)


def parse_box(text: str) -> tuple[int, int, int, int]:
    parts = [int(v) for v in text.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("box must be x0,y0,x1,y1")
    return parts[0], parts[1], parts[2], parts[3]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", help="source image, used to check the canvas size")
    ap.add_argument("out", help="mask PNG to write (white = repaint)")
    ap.add_argument("--size", default=f"{W}x{H}", help="expected WxH, default 832x1216")
    ap.add_argument("--box", action="append", type=parse_box, required=True,
                    help="repaint region x0,y0,x1,y1; repeatable")
    args = ap.parse_args()

    size = parse_size(args.size)
    with Image.open(args.src) as src:
        if src.size != size:
            raise SystemExit(f"source is {src.size}, expected {size}")

    mask = Image.new("L", size, 0)
    for box in args.box:
        mask.paste(255, box)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    mask.save(out, format="PNG")
    print(f"{out} {mask.size[0]}x{mask.size[1]} boxes={args.box}")


if __name__ == "__main__":
    main()
