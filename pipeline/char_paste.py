"""Paste a rendered character crop back into the working canvas through its soft mask.

Only the mask's interior is taken from the render; everything outside stays bit-identical
to the canvas, so the crop's framing influence costs nothing in the untouched areas.

usage: python char_paste.py sky|sea <rendered_crop.png> <canvas_in.png> <canvas_out.png>
"""
import json
import os
import sys

import numpy as np
from PIL import Image

TASK = r"G:\task_manage\roots\pixiv_publishing\task\theme20260920"


def main():
    name, rendered, canvas_in, canvas_out = sys.argv[1:5]
    with open(os.path.join(TASK, "crop_%s.json" % name), encoding="utf-8") as fh:
        meta = json.load(fh)
    box = tuple(meta["box"])

    canvas = Image.open(canvas_in).convert("RGB")
    patch = Image.open(rendered).convert("RGB")
    if patch.size != (box[2] - box[0], box[3] - box[1]):
        patch = patch.resize((box[2] - box[0], box[3] - box[1]), Image.LANCZOS)

    alpha = Image.open(meta["mask"]).convert("L").crop(box)
    region = canvas.crop(box)
    blended = Image.composite(patch, region, alpha)
    canvas.paste(blended, box[:2])
    canvas.save(canvas_out)
    print("pasted %s %s -> %s at %s" % (name, patch.size, os.path.basename(canvas_out), box))


if __name__ == "__main__":
    main()
