"""Cut the character's masked area out of the working canvas so it can be rendered alone.

Why: a mask only says WHERE the model may paint, never HOW BIG the subject should be.
On a full canvas the region can be a small share of the frame, and the scene prior wins --
the model draws a tiny figure in the middle. Cropped to the silhouette the same mask
covers a third of the frame, so the framing prior points the right way and the pass costs
a fraction of the time.

usage:
  python char_crop.py sky|sea [--base IMG] [--mask IMG] [--margin PX]
    -> input/dsh_edit/km_<name>_crop[_mask].png + crop_<name>.json
"""
import argparse
import json
import os

import numpy as np
from PIL import Image

TASK = r"G:\task_manage\roots\pixiv_publishing\task\theme20260920"
DEST = r"G:\ComfyUI_new\input\dsh_edit"
DEFAULT_BASE = os.path.join(TASK, "user_work", "sky_merge_edit.png")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--mask", default=None)
    # px of real background kept around the silhouette so the model has context to continue
    ap.add_argument("--margin", type=int, default=60)
    args = ap.parse_args()

    name = args.name
    mask_path = args.mask or os.path.join(TASK, "ps_edit", "uw_mask_%s.png" % name)
    base = Image.open(args.base).convert("RGB")
    mask = Image.open(mask_path).convert("L")
    assert base.size == mask.size, (base.size, mask.size)

    m = np.asarray(mask) > 127
    rows, cols = np.where(m)
    x0, x1 = int(cols.min()), int(cols.max()) + 1
    y0, y1 = int(rows.min()), int(rows.max()) + 1

    box = (max(0, x0 - args.margin), max(0, y0 - args.margin),
           min(base.width, x1 + args.margin), min(base.height, y1 + args.margin))

    crop_img = base.crop(box)
    crop_mask = mask.crop(box)
    crop_img.save(os.path.join(DEST, "km_%s_crop.png" % name))
    crop_mask.save(os.path.join(DEST, "km_%s_crop_mask.png" % name))
    with open(os.path.join(TASK, "crop_%s.json" % name), "w", encoding="utf-8") as fh:
        json.dump({"box": box, "base": args.base, "mask": mask_path}, fh)

    inside = (np.asarray(crop_mask) > 127).mean()
    print("%s box=%s crop=%dx%d  mask=%.1f%% of crop (was %.1f%% of full)"
          % (name, box, crop_img.width, crop_img.height, 100 * inside,
             100.0 * m.mean()))


if __name__ == "__main__":
    main()
