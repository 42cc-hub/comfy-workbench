"""看局部：crop_view.py SRC.png OUT.png x0,y0,x1,y1 [--scale 2] [--grid 50]"""
import argparse

from PIL import Image, ImageDraw

ap = argparse.ArgumentParser()
ap.add_argument('src')
ap.add_argument('out')
ap.add_argument('box')
ap.add_argument('--scale', type=float, default=2.0)
ap.add_argument('--grid', type=int, default=50)
a = ap.parse_args()
x0, y0, x1, y1 = [int(v) for v in a.box.split(',')]
im = Image.open(a.src).convert('RGB')
print('src size', im.size)
c = im.crop((x0, y0, x1, y1))
if a.scale != 1:
    c = c.resize((int(c.width * a.scale), int(c.height * a.scale)), Image.LANCZOS)
d = ImageDraw.Draw(c)
if a.grid:
    step = a.grid * a.scale
    n = 0
    x = 0.0
    while x <= c.width:
        d.line([(x, 0), (x, c.height)], fill=(0, 255, 0), width=1)
        d.text((x + 2, 2), str(int(x0 + x / a.scale)), fill=(0, 255, 0))
        x += step
    y = 0.0
    while y <= c.height:
        d.line([(0, y), (c.width, y)], fill=(0, 255, 0), width=1)
        d.text((2, y + 2), str(int(y0 + y / a.scale)), fill=(0, 255, 0))
        y += step
c.save(a.out)
print('->', a.out, c.size)
