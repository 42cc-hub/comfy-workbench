r"""把"云端/外部编辑器改好的裁切块"按蒙版贴回原图（羽化过渡），并顺手核对它有没有越界改。

为什么单独有它：云端图像编辑（百炼 qwen-image-edit-max、GPT-image）都**守不住蒙版外侧**——
实测 GPT-image 交回来的图，蒙版外仍有 3.57% 的像素差了 >12（全局色调微差，不是错位：
±6px 平移试过，最佳仍是 0,0）。所以合并时**只贴蒙版内那块**，蒙版外一律用原图像素。

用法：
    python merge_masked.py RESULT.png OUT.png --base BASE.png --mask MASK.png
           [--box 40,0,680,960] [--feather 4]
说明：--mask 是**裁切块尺寸**的蒙版（白=可编辑）；RESULT 会被缩放到 box 的尺寸再贴。
"""
import argparse

import numpy as np
from PIL import Image, ImageFilter

ap = argparse.ArgumentParser()
ap.add_argument('result')
ap.add_argument('out')
ap.add_argument('--base', required=True, help='原图（3000px 那张）')
ap.add_argument('--mask', required=True, help='裁切块尺寸的白底蒙版（白=可编辑区）')
ap.add_argument('--box', required=True, help='裁切框 x0,y0,x1,y1（原图坐标）')
ap.add_argument('--feather', type=float, default=4.0)
a = ap.parse_args()
x0, y0, x1, y1 = [int(v) for v in a.box.split(',')]
bw, bh = x1 - x0, y1 - y0

base = Image.open(a.base).convert('RGB')
crop = base.crop((x0, y0, x1, y1))
res = Image.open(a.result).convert('RGB').resize((bw, bh), Image.LANCZOS)
mask = Image.open(a.mask).convert('L').resize((bw, bh), Image.NEAREST)

m = np.asarray(mask) > 127
d = np.abs(np.asarray(crop).astype(np.int16) - np.asarray(res).astype(np.int16)).max(axis=2)
print('蒙版内改动 %.2f%%   蒙版外改动>12 %.4f%%（应≈0，说明对方守住了蒙版）'
      % (100 * (d > 12)[m].mean(), 100 * (d > 12)[~m].mean()))

soft = mask.filter(ImageFilter.GaussianBlur(a.feather))
out = base.copy()
out.paste(res, (x0, y0), soft)
out.save(a.out)
print('合并 -> %s %s' % (a.out, out.size))
