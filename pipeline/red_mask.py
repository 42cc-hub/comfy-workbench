r"""用通道分离取"红绳"蒙版：红度 R-max(G,B) > thr 的连通块，按面积/边框筛掉非绳子（挂轴朱印、红蒲团）。

用法：python red_mask.py SRC.png OUT.png [--thr 40] [--dilate 6] [--feather 5]
        [--drop x0,y0,x1,y1 ...] [--overlay F.png] [--min-area 200]
"""
import argparse

import numpy as np
from PIL import Image
from scipy import ndimage

ap = argparse.ArgumentParser()
ap.add_argument('src')
ap.add_argument('out')
ap.add_argument('--thr', type=int, default=40, help='（保留给纯 R-max(G,B) 判据，默认用 HSV）')
ap.add_argument('--hsv', action='store_true', default=True,
                help='用 HSV 色相判"正红"：地板是暖棕(色相 ~20-35°)、蒲团是暗红，靠色相/明度分开')
ap.add_argument('--hue-max', type=float, default=18.0)
ap.add_argument('--sat-min', type=float, default=0.45)
ap.add_argument('--val-min', type=float, default=0.30)
ap.add_argument('--dilate', type=int, default=6)
ap.add_argument('--feather', type=float, default=5.0)
ap.add_argument('--drop', action='append', default=[], help='丢掉这个框内的连通块 x0,y0,x1,y1（可重复）')
ap.add_argument('--min-area', type=int, default=200)
ap.add_argument('--overlay')
a = ap.parse_args()

im = Image.open(a.src).convert('RGB')
arr = np.asarray(im).astype(np.int16)
hsv = np.asarray(im.convert('HSV')).astype(np.float32)
hue = hsv[..., 0] * 360.0 / 255.0
sat = hsv[..., 1] / 255.0
val = hsv[..., 2] / 255.0
red = ((hue <= a.hue_max) | (hue >= 360.0 - a.hue_max)) & (sat >= a.sat_min) & (val >= a.val_min)
print('HSV 红 %.3f%%（色相<=%.0f° 或 >=%.0f°，S>=%.2f，V>=%.2f）'
      % (100 * red.mean(), a.hue_max, 360 - a.hue_max, a.sat_min, a.val_min))
lab, n = ndimage.label(red)
print('红像素 %.3f%%  连通块 %d 个' % (100 * red.mean(), n))
drops = [[int(v) for v in d.split(',')] for d in a.drop]
keep = np.zeros_like(red)
for i in range(1, n + 1):
    ys, xs = np.where(lab == i)
    if len(ys) < a.min_area:
        continue
    bx = (xs.min(), ys.min(), xs.max(), ys.max())
    hit = any(bx[0] >= d[0] and bx[1] >= d[1] and bx[2] <= d[2] and bx[3] <= d[3] for d in drops)
    print('  #%d 面积%6d bbox x%d-%d y%d-%d %s' % (i, len(ys), bx[0], bx[2], bx[1], bx[3], 'DROP' if hit else 'keep'))
    if not hit:
        keep |= (lab == i)

m = ndimage.binary_fill_holes(keep)
if a.dilate:
    m = ndimage.binary_dilation(m, iterations=a.dilate)
soft = ndimage.gaussian_filter(m.astype(np.float32), a.feather) if a.feather else m.astype(np.float32)
soft = np.clip(soft / max(soft.max(), 1e-6), 0, 1)
Image.fromarray((soft * 255).astype(np.uint8), 'L').save(a.out)
ys, xs = np.where(m)
print('保留 %.3f%%  bbox x%d-%d y%d-%d -> %s' % (100 * m.mean(), xs.min(), xs.max(), ys.min(), ys.max(), a.out))

if a.overlay:
    base = np.asarray(im).astype(np.float32)
    tint = np.zeros_like(base)
    tint[..., 1] = 255
    al = soft[..., None] * 0.6
    ov = (base * (1 - al) + tint * al).astype(np.uint8)
    Image.fromarray(ov).save(a.overlay)
    print('overlay ->', a.overlay)
