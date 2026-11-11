"""Derive an inpaint mask from the difference between two images.

Workflow this exists for: a human retouches a base render by hand (e.g. draws a
bow that the model refuses to size correctly), then we repaint ONLY the changed
region at moderate denoise so the result keeps AI texture without disturbing
anything else.  Asking the human to paint a mask as well is redundant work --
the pixel diff already says exactly where they drew.

usage:
    python make_diff_mask.py BASE.png EDITED.png OUT_MASK.png [--threshold 12] [--dilate 28] [--feather 8]

Writes a white-on-black RGB PNG (white = repaint this).
--dilate is deliberately generous: the repaint needs surrounding context or the
model fills the masked area with flat colour (see root README pitfall 6).
"""
import argparse
import sys

import numpy as np
from PIL import Image, ImageFilter


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("edited")
    ap.add_argument("out")
    ap.add_argument("--threshold", type=int, default=12,
                    help="per-pixel max channel delta counted as 'changed' (0-255)")
    ap.add_argument("--dilate", type=int, default=28,
                    help="grow the changed region by this many px before feathering")
    ap.add_argument("--feather", type=int, default=8,
                    help="gaussian blur radius on the mask edge; 0 = hard edge")
    args = ap.parse_args()

    base = Image.open(args.base).convert("RGB")
    edited = Image.open(args.edited).convert("RGB")
    if base.size != edited.size:
        print(f"size mismatch: base {base.size} vs edited {edited.size}", file=sys.stderr)
        return 1

    delta = np.abs(
        np.asarray(base, dtype=np.int16) - np.asarray(edited, dtype=np.int16)
    ).max(axis=2)
    changed = (delta > args.threshold).astype(np.uint8) * 255

    mask = Image.fromarray(changed, mode="L")
    size = mask.size
    if args.dilate > 0:
        # MaxFilter needs an odd kernel; it is symmetric so a single pass grows
        # the region by (size-1)/2 in every direction.
        r = args.dilate
        while r > 0:
            step = min(r, 12)
            mask = mask.filter(ImageFilter.MaxFilter(step * 2 + 1))
            r -= step
    if args.feather > 0:
        mask = mask.filter(ImageFilter.GaussianBlur(args.feather))

    covered = np.asarray(mask) > 127
    print(f"mask {size[0]}x{size[1]}  changed {covered.mean() * 100:.2f}% of pixels")
    if not covered.any():
        print("nothing changed -- threshold too high, or the edited file equals the base",
              file=sys.stderr)
        return 1

    Image.fromarray(np.asarray(mask), mode="L").convert("RGB").save(args.out)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
