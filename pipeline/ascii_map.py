"""把一块区域打成 ASCII 图：R=红绳 S=肤色 .=背景 其它=b，用来定蒙版边界。

用法：python ascii_map.py SRC.png x0,y0,x1,y1 [--step 4]
"""
import argparse

import numpy as np
from PIL import Image

ap = argparse.ArgumentParser()
ap.add_argument('src')
ap.add_argument('box')
ap.add_argument('--step', type=int, default=4)
a = ap.parse_args()
x0, y0, x1, y1 = [int(v) for v in a.box.split(',')]
arr = np.asarray(Image.open(a.src).convert('RGB')).astype(np.int16)
s = a.step
hdr = '     ' + ''.join(('|' if (x0 + i * s) % 40 < s else ' ') for i in range((x1 - x0) // s))
print('x from %d to %d (每 | 是 40px)' % (x0, x1))
print(hdr)
for y in range(y0, y1, s):
    row = []
    for x in range(x0, x1, s):
        r, g, b = arr[y, x]
        if r - max(g, b) > 45:
            row.append('R')
        elif r > 150 and g > 110 and b > 90 and r > g > b:
            row.append('S')          # 肤色
        elif max(r, g, b) < 70:
            row.append('.')
        elif b > r and b > g:
            row.append('b')          # 夜空/树
        else:
            row.append('?')
    print('%4d ' % y + ''.join(row))
print(hdr)
