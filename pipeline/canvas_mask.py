r"""画布两层 → 重绘蒙版：L1(要重绘) − L2(要保留)，再膨胀/羽化，并出叠加图。

用法：python canvas_mask.py --rope canvas_rope2\layer_L1.png --keep canvas_rope2\layer_L2.png
        --src out_rp\midautumn_rope05.png --out out_rp\mask_wrist2.png
        [--overlay out_rp\overlay_wrist2.png] [--dilate 6] [--feather 4] [--box x0,y0,x1,y1]
"""
import argparse

import numpy as np
from PIL import Image
from scipy import ndimage


def hard(path, size):
    im = Image.open(path)
    if im.size != size:
        im = im.resize(size, Image.LANCZOS)
    arr = np.asarray(im)
    if arr.ndim == 3 and arr.shape[2] in (2, 4):
        h = arr[..., -1] > 127
    elif arr.ndim == 3:
        h = arr[..., :3].max(axis=2) > 127
    else:
        h = arr > 127
    return h


ap = argparse.ArgumentParser()
ap.add_argument('--rope', required=True)
ap.add_argument('--keep')
ap.add_argument('--src', required=True)
ap.add_argument('--out', required=True)
ap.add_argument('--overlay')
ap.add_argument('--dilate', type=int, default=6)
ap.add_argument('--feather', type=float, default=4.0)
ap.add_argument('--box', help='只保留这个区域内的蒙版 x0,y0,x1,y1')
a = ap.parse_args()

src = Image.open(a.src).convert('RGB')
r = hard(a.rope, src.size)
if a.keep:
    k = hard(a.keep, src.size)
    r = r & ~k
    print('keep 层 %.3f%%' % (100.0 * k.mean()))
if a.box:
    x0, y0, x1, y1 = [int(v) for v in a.box.split(',')]
    w = np.zeros_like(r)
    w[y0:y1, x0:x1] = True
    r = r & w
print('rope 层 %.3f%%' % (100.0 * r.mean()))
solid = ndimage.binary_fill_holes(r)
grown = ndimage.binary_dilation(solid, iterations=a.dilate) if a.dilate else solid
soft = ndimage.gaussian_filter(grown.astype(np.float32), a.feather) if a.feather else grown.astype(np.float32)
soft = np.clip(soft / max(soft.max(), 1e-6), 0, 1)
Image.fromarray((soft * 255).astype(np.uint8), 'L').save(a.out)
ys, xs = np.where(grown)
print('grown %.3f%%  bbox x%d-%d y%d-%d -> %s' % (100.0 * grown.mean(), xs.min(), xs.max(), ys.min(), ys.max(), a.out))

if a.overlay:
    base = np.asarray(src).astype(np.float32)
    tint = np.zeros_like(base)
    tint[..., 0] = 255
    al = soft[..., None] * 0.6
    ov = (base * (1 - al) + tint * al).astype(np.uint8)
    pad = 80
    x0 = max(0, xs.min() - pad)
    y0 = max(0, ys.min() - pad)
    im = Image.fromarray(ov).crop((x0, y0, min(src.width, xs.max() + pad), min(src.height, ys.max() + pad)))
    if im.width < 700:
        f = 700.0 / im.width
        im = im.resize((int(im.width * f), int(im.height * f)), Image.LANCZOS)
    im.save(a.overlay)
    print('overlay ->', a.overlay, im.size)
