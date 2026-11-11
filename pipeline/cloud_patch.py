r"""把云端（百炼）改好的裁切块合回原图。

两种模式：
  rect —— 整个矩形（内缩＋羽化）都取云端结果；只在"云端没有改动天空色调"时可用。
  bird —— **只合并主体轮廓**（旧的＋新的暗色剪影，膨胀＋羽化），天空/背景逐像素保留原图。
          本次实测：百炼把夜空画亮了 13 个灰阶，rect 模式会在绳子两侧留下一圈蓝色光晕，
          所以改用 bird 模式并先把云端的天空色调对齐（--match-sky）。

红绳像素在任何模式下都保留原图：图像编辑模型按语义重画，绳子走向必然漂移
（这次左边缘入画高度差了 56px），羽化救不回来，只能不让它参与合并。

用法：python cloud_patch.py BASE.png EDITED.png OUT.png x0,y0,x1,y1
        [--mode bird|rect] [--inset 45] [--feather 25] [--bird-grow 8] [--bird-feather 7]
        [--red-thr 40] [--red-grow 8] [--match-sky] [--preview FILE]
"""
import argparse
import os
import sys

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cjk_font import font  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('base')
ap.add_argument('edited')
ap.add_argument('out')
ap.add_argument('box')
ap.add_argument('--mode', choices=('bird', 'rect'), default='bird')
ap.add_argument('--inset', type=int, default=45)
ap.add_argument('--feather', type=float, default=25.0)
ap.add_argument('--bird-grow', type=int, default=8)
ap.add_argument('--bird-feather', type=float, default=7.0)
ap.add_argument('--red-thr', type=int, default=40)
ap.add_argument('--red-grow', type=int, default=8)
ap.add_argument('--no-protect-red', dest='protect_red', action='store_false',
                help='连红绳也用云端像素覆盖（用户要自己在 PS 里衔接时用这个）')
ap.add_argument('--match-sky', action='store_true')
ap.add_argument('--preview')
a = ap.parse_args()

x0, y0, x1, y1 = [int(v) for v in a.box.split(',')]
base = Image.open(a.base).convert('RGB')
base_c = base.crop((x0, y0, x1, y1))
bw, bh = base_c.size
bail_s = Image.open(a.edited).convert('RGB').resize((bw, bh), Image.LANCZOS)

B = np.asarray(base_c).astype(np.float32)
E = np.asarray(bail_s).astype(np.float32)


def red_of(arr):
    r = (arr[..., 0] - np.maximum(arr[..., 1], arr[..., 2])) > a.red_thr
    return ndimage.binary_dilation(r, iterations=a.red_grow) if a.red_grow else r


def subject_of(arr):
    """暗色剪影（燕子）＋ 橙喙；夜空是 (b-r) 很大、r 很低的蓝，不会被选中。"""
    dark = ((arr[..., 2] - arr[..., 0]) < 35) & (arr[..., 0] < 100) & (arr[..., 1] < 100)
    beak = (arr[..., 0] > 150) & (arr[..., 2] < 130) & (arr[..., 1] > 60)
    return ndimage.binary_fill_holes(dark | beak)


keep_rope = (red_of(B) | red_of(E)) if a.protect_red else np.zeros(B.shape[:2], bool)
subj = subject_of(B) | subject_of(E)

if a.match_sky:
    sky = ~subject_of(E) & ~red_of(E)
    off = np.median(B[sky] - E[sky], axis=0)
    E = np.clip(E + off, 0, 255)
    print('  天空色调对齐 offset %s' % np.round(off, 2))

hard = ndimage.binary_dilation(subj, iterations=a.bird_grow)
if a.mode == 'bird':
    m = ndimage.gaussian_filter(hard.astype(np.float32), a.bird_feather)
    rect = np.zeros((bh, bw), np.float32)
    rect[a.inset:bh - a.inset, a.inset:bw - a.inset] = 1.0
    m = m * rect
    # 羽化环里没有主体，两边都是夜空：取更暗的那个（原图的夜空），否则云端那层偏亮的天空
    # 会在燕子外面糊出一圈蓝光晕。主体区域内仍用云端像素（bird 比天空暗，min 会吃掉它）。
    E = np.where(hard[..., None], E, np.minimum(B, E))
else:
    rect = np.zeros((bh, bw), np.float32)
    rect[a.inset:bh - a.inset, a.inset:bw - a.inset] = 1.0
    m = ndimage.gaussian_filter(rect, a.feather)
m = np.clip(m / max(m.max(), 1e-6), 0, 1) * (~keep_rope)

blend = np.clip(B * (1 - m[..., None]) + E * m[..., None], 0, 255).astype(np.uint8)
out = base.copy()
out.paste(Image.fromarray(blend), (x0, y0))
out.save(a.out)

print('合并(%s) → %s' % (a.mode, a.out))
for nm, s in (('原图主体', subject_of(B)), ('云端主体', subject_of(E))):
    ys, xs = np.where(s)
    print('  %s bbox 裁切内 x%d-%d y%d-%d  (画布 %dx%d, inset %d)'
          % (nm, xs.min(), xs.max(), ys.min(), ys.max(), bw, bh, a.inset))
print('  红绳保护 %.2f%%  主体 %.2f%%  实际合并 %.2f%%'
      % (100 * keep_rope.mean(), 100 * subj.mean(), 100 * (m > 0.5).mean()))

if a.preview:
    gap, lh = 10, 30
    tiles = [base_c, Image.fromarray(E.astype(np.uint8)), Image.fromarray(blend)]
    sheet = Image.new('RGB', (bw * 3 + gap * 2, bh + lh), (16, 16, 18))
    for i, t in enumerate(tiles):
        sheet.paste(t, (i * (bw + gap), lh))
    dr = ImageDraw.Draw(sheet)
    for i, lab in enumerate(('原图裁切', '百炼(对齐后)', '合并后')):
        dr.text((i * (bw + gap) + 6, 4), lab, fill=(255, 220, 80), font=font(18))
    sheet.save(a.preview)
    print('  preview ->', a.preview)
