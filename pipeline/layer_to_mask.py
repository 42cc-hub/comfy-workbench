"""Convert one human-canvas layer into a soft inpaint mask.

The canvas exports one PNG per layer, transparent where unpainted. This is the third
time this conversion was needed (tail, head, face), so it lives here rather than being
re-written per task.

usage:
    python layer_to_mask.py --layer <layer_L1.png> --out <mask.png>
                            [--dilate 10] [--feather 3.5]
"""
import argparse

import numpy as np
from PIL import Image
from scipy import ndimage


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--layer", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--dilate", type=int, default=10)
    ap.add_argument("--feather", type=float, default=3.5)
    args = ap.parse_args()

    raw = Image.open(args.layer)
    arr = np.asarray(raw)
    if raw.mode in ("RGBA", "LA"):
        hard = arr[..., -1] > 127
    else:
        hard = arr[..., :3].max(axis=2) > 127

    solid = ndimage.binary_fill_holes(hard)
    grown = ndimage.binary_dilation(solid, iterations=args.dilate) if args.dilate else solid
    soft = ndimage.gaussian_filter(grown.astype(np.float32), args.feather) if args.feather else grown.astype(np.float32)
    soft = np.clip(soft / max(soft.max(), 1e-6), 0, 1)
    Image.fromarray((soft * 255).astype(np.uint8), "L").save(args.out)

    rows, cols = np.where(grown)
    print("painted=%.2f%%  grown=%.2f%%  bbox x[%d..%d] y[%d..%d]  -> %s"
          % (100 * hard.mean(), 100 * grown.mean(), cols.min(), cols.max(),
             rows.min(), rows.max(), args.out))


if __name__ == "__main__":
    main()
