r"""同一块区域叠 N 张图（1:1 判图用）。sheet3.py OUT.png x0,y0,x1,y1 --labels a,b,c IMG1 IMG2 IMG3 [--scale 2]"""
import argparse
import os
import sys

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cjk_font import font  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('box')
ap.add_argument('--labels', required=True)
ap.add_argument('--scale', type=float, default=2.0)
ap.add_argument('--cols', type=int, default=1)
ap.add_argument('imgs', nargs='+')
a = ap.parse_args()
x0, y0, x1, y1 = [int(v) for v in a.box.split(',')]
labels = a.labels.split(',')
ims = []
for p in a.imgs:
    im = Image.open(p).convert('RGB').crop((x0, y0, x1, y1))
    if a.scale != 1:
        im = im.resize((int(im.width * a.scale), int(im.height * a.scale)), Image.LANCZOS)
    ims.append(im)
w, h = ims[0].size
lh, gap = 30, 8
cols = max(1, a.cols)
rows = (len(ims) + cols - 1) // cols
sheet = Image.new('RGB', (w * cols + gap * (cols - 1), (h + lh) * rows + gap * (rows - 1)), (16, 16, 18))
d = ImageDraw.Draw(sheet)
for i, im in enumerate(ims):
    r, c = divmod(i, cols)
    x = c * (w + gap)
    y = r * (h + lh + gap)
    sheet.paste(im, (x, y + lh))
    d.text((x + 6, y + 4), labels[i] if i < len(labels) else str(i), fill=(255, 220, 80), font=font(20))
sheet.save(a.out)
print('->', a.out, sheet.size)
