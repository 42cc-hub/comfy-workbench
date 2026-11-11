r"""两张同源改图按竖线合成：x<split 取 A，x>split 取 B，交界处横向渐变。

前提：A/B 只在蒙版内有差异，所以渐变在蒙版外是空操作，不会动背景。
用法：python composite_split.py A.png B.png OUT.png --split 940 --feather 30
"""
import argparse

import numpy as np
from PIL import Image

ap = argparse.ArgumentParser()
ap.add_argument('a')
ap.add_argument('b')
ap.add_argument('out')
ap.add_argument('--split', type=int, required=True)
ap.add_argument('--feather', type=int, default=24)
a = ap.parse_args()
A = np.asarray(Image.open(a.a).convert('RGB')).astype(np.float32)
B = np.asarray(Image.open(a.b).convert('RGB')).astype(np.float32)
if A.shape != B.shape:
    raise SystemExit('size mismatch %s vs %s' % (A.shape, B.shape))
w = A.shape[1]
x = np.arange(w, dtype=np.float32)
lo, hi = a.split - a.feather / 2.0, a.split + a.feather / 2.0
t = np.clip((x - lo) / max(hi - lo, 1e-6), 0, 1)[None, :, None]
out = np.clip(A * (1 - t) + B * t, 0, 255).astype(np.uint8)
Image.fromarray(out).save(a.out)
d = np.abs(A - B).max(axis=2)
print('A/B diff>12 %.4f%%  合成 -> %s %s' % (100.0 * (d > 12).mean(), a.out, (w, A.shape[0])))
