"""程序化画**麻将牌面**，并把牌按透视贴进画面。

为什么需要它：模型画不对麻将牌面（主 README 坑 31 —— 俯视特写里给的是绿绒台面上的白色空矩形，
一个字符都没有）。所以"牌面要有语义"的镜头（她的散牌 / 对家的和牌 / 牌背记号）走这条路：
程序画正确的牌 → 按四点透视贴进去。

用法：
    python mahjong_tiles.py sheet --out tiles.png          # 全部 34 种 + 牌背，自检用
    python mahjong_tiles.py paste --base in.png --out o.png \
        --tile m1 --quad 100,600,180,610,175,690,95,680 \
        --tile z5 --quad ...                                # 可重复；quad 是 TL,TR,BR,BL 的 x,y

牌记号（spec）：`m1..m9` 万 / `p1..p9` 筒 / `s1..s9` 索 / `z1..z7` 东南西北中发白 / `b` 牌背
"""
from __future__ import annotations

import argparse
import os
import sys

import cv2
import numpy as np

FONT_CJK = r'C:\Windows\Fonts\msyh.ttc'
FONT_CJK_BOLD = r'C:\Windows\Fonts\msyhbd.ttc'
IVORY = (222, 236, 244)          # BGR
EDGE_DARK = (150, 165, 175)
EDGE_LIGHT = (250, 252, 255)
BLUE = (170, 70, 30)             # BGR（深蓝）
GREEN = (70, 130, 40)
RED = (40, 40, 190)
BLACK = (40, 40, 45)
ZNAMES = ['東', '南', '西', '北', '中', '發', '白']


def _pil_font(px, bold=False):
    from PIL import ImageFont
    for p in ((FONT_CJK_BOLD if bold else FONT_CJK), FONT_CJK):
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, px)
            except Exception:
                continue
    return None


def _text(img, txt, cx, cy, px, color, bold=True):
    """在 BGR ndarray 上以中心 (cx,cy) 画字（用 PIL，能画中日文）。"""
    from PIL import Image, ImageDraw
    f = _pil_font(px, bold)
    if f is None:
        cv2.putText(img, txt, (int(cx - px), int(cy + px * 0.4)), cv2.FONT_HERSHEY_SIMPLEX,
                    px / 30.0, color, 2, cv2.LINE_AA)
        return
    pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    d = ImageDraw.Draw(pil)
    box = d.textbbox((0, 0), txt, font=f)
    d.text((cx - (box[2] - box[0]) / 2 - box[0], cy - (box[3] - box[1]) / 2 - box[1]), txt,
           font=f, fill=(int(color[2]), int(color[1]), int(color[0])))
    img[:] = cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)


def _dot(img, cx, cy, r, color, ring=None):
    cv2.circle(img, (int(cx), int(cy)), int(r), color, -1, cv2.LINE_AA)
    if ring is not None:
        cv2.circle(img, (int(cx), int(cy)), int(r * 0.55), ring, max(1, int(r * 0.18)), cv2.LINE_AA)
        cv2.circle(img, (int(cx), int(cy)), max(1, int(r * 0.16)), ring, -1, cv2.LINE_AA)


def _stick(img, cx, cy, w, h, color):
    cv2.rectangle(img, (int(cx - w / 2), int(cy - h / 2)), (int(cx + w / 2), int(cy + h / 2)),
                  color, -1, cv2.LINE_AA)
    cv2.circle(img, (int(cx), int(cy - h / 2)), int(w / 2), color, -1, cv2.LINE_AA)
    cv2.circle(img, (int(cx), int(cy + h / 2)), int(w / 2), color, -1, cv2.LINE_AA)


def face(spec: str, size: int) -> np.ndarray:
    """画一张牌面（正方形 size×size，BGR）。"""
    img = np.full((size, size, 3), IVORY, np.uint8)
    kind, rank = spec[0], (int(spec[1]) if len(spec) > 1 and spec[1].isdigit() else 0)
    s = size
    if kind == 'm':
        num = '一二三四五六七八九'[rank - 1]
        _text(img, num, s * 0.5, s * 0.27, int(s * 0.34), RED)
        _text(img, '萬', s * 0.5, s * 0.70, int(s * 0.40), RED)
    elif kind == 'p':
        layout = {
            1: [(0.5, 0.5, 0.30)],
            2: [(0.5, 0.30, 0.19), (0.5, 0.70, 0.19)],
            3: [(0.27, 0.25, 0.16), (0.5, 0.5, 0.16), (0.73, 0.75, 0.16)],
            4: [(0.31, 0.31, 0.17), (0.69, 0.31, 0.17), (0.31, 0.69, 0.17), (0.69, 0.69, 0.17)],
            5: [(0.28, 0.28, 0.15), (0.72, 0.28, 0.15), (0.5, 0.5, 0.15),
                (0.28, 0.72, 0.15), (0.72, 0.72, 0.15)],
            6: [(0.31, 0.22, 0.14), (0.69, 0.22, 0.14), (0.31, 0.5, 0.14),
                (0.69, 0.5, 0.14), (0.31, 0.78, 0.14), (0.69, 0.78, 0.14)],
            7: [(0.25, 0.20, 0.12), (0.5, 0.27, 0.12), (0.75, 0.34, 0.12),
                (0.32, 0.66, 0.14), (0.68, 0.66, 0.14), (0.32, 0.86, 0.14), (0.68, 0.86, 0.14)],
            8: [(0.32, y, 0.105) for y in (0.16, 0.39, 0.62, 0.85)]
               + [(0.68, y, 0.105) for y in (0.16, 0.39, 0.62, 0.85)],
            9: [(0.25, 0.22, 0.13), (0.5, 0.22, 0.13), (0.75, 0.22, 0.13),
                (0.25, 0.5, 0.13), (0.5, 0.5, 0.13), (0.75, 0.5, 0.13),
                (0.25, 0.78, 0.13), (0.5, 0.78, 0.13), (0.75, 0.78, 0.13)],
        }[rank]
        cols = {1: [BLUE], 2: [GREEN, BLUE], 3: [BLUE, GREEN, RED],
                4: [BLUE], 5: [BLUE, BLUE, RED, BLUE, BLUE], 6: [GREEN, GREEN, RED, RED, BLUE, BLUE],
                7: [GREEN, GREEN, GREEN, RED, RED, RED, RED], 8: [BLUE],
                9: [GREEN, GREEN, GREEN, RED, RED, RED, BLUE, BLUE, BLUE]}[rank]
        for i, (fx, fy, fr) in enumerate(layout):       # 颜色表可短于位置表（zip 会截断 → 画不出全部）
            col = cols[i % len(cols)]
            ring = (250, 250, 250) if fr > 0.2 else None
            _dot(img, fx * s, fy * s, fr * s, col, ring)
    elif kind == 's':
        if rank == 1:                      # 一索 = 鸟
            cv2.ellipse(img, (int(s * .5), int(s * .55)), (int(s * .16), int(s * .22)), 0, 0, 360,
                        GREEN, -1, cv2.LINE_AA)
            cv2.circle(img, (int(s * .5), int(s * .30)), int(s * .09), GREEN, -1, cv2.LINE_AA)
            cv2.circle(img, (int(s * .53), int(s * .28)), max(1, int(s * .02)), RED, -1, cv2.LINE_AA)
            cv2.ellipse(img, (int(s * .5), int(s * .80)), (int(s * .17), int(s * .05)), 0, 0, 360,
                        RED, -1, cv2.LINE_AA)
        else:
            rows = {2: [1, 1], 3: [1, 1, 1], 4: [2, 2], 5: [2, 1, 2], 6: [3, 3], 7: [1, 3, 3],
                    8: [4, 4], 9: [3, 3, 3]}[rank]
            hgt = s / (len(rows) + 0.6)
            y = hgt * 0.8
            for ri, n in enumerate(rows):
                wdt = s * 0.16
                gap = s * 0.62 / max(1, n - 1) if n > 1 else 0
                x0 = s * 0.5 - (gap * (n - 1)) / 2
                for k in range(n):
                    col = RED if (rank == 5 and ri == 1) or (rank == 7 and ri == 0) else GREEN
                    _stick(img, x0 + k * gap, y, wdt, hgt * 0.72, col)
                y += hgt
    elif kind == 'z':
        ch = ZNAMES[rank - 1]
        col = RED if ch == '中' else (GREEN if ch == '發' else BLUE)
        if ch == '白':
            cv2.rectangle(img, (int(s * .18), int(s * .18)), (int(s * .82), int(s * .82)), BLUE,
                          max(2, int(s * .06)), cv2.LINE_AA)
        else:
            _text(img, ch, s * .5, s * .52, int(s * .58), col)
    return img


def tile(spec: str, w: int, h: int, rot=0) -> np.ndarray:
    """带倒角的整张牌（正面朝上），w×h（竖着）= 立在桌上看的样子。"""
    body = np.full((h, w, 3), IVORY, np.uint8)
    cv2.rectangle(body, (0, 0), (w - 1, h - 1), EDGE_LIGHT, 2)
    cv2.rectangle(body, (0, int(h * 0.86)), (w - 1, h - 1), EDGE_DARK, -1)
    f = face(spec, int(min(w, h * 0.86) * 0.94))
    fh, fw = f.shape[:2]
    y0, x0 = int(h * 0.03), int((w - fw) / 2)
    body[y0:y0 + fh, x0:x0 + fw] = f
    if rot:
        m = cv2.getRotationMatrix2D((w / 2, h / 2), rot, 1.0)
        body = cv2.warpAffine(body, m, (w, h), flags=cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=IVORY)
    return body


def back(w: int, h: int) -> np.ndarray:
    """牌背（青绿，带一圈深色边）—— 做记号那张用得上。"""
    b = np.full((h, w, 3), (120, 150, 90), np.uint8)
    cv2.rectangle(b, (0, 0), (w - 1, h - 1), (80, 105, 55), 2)
    cv2.rectangle(b, (int(w * .12), int(h * .10)), (int(w * .88), int(h * .90)), (140, 175, 105), -1)
    return b


def make(spec: str, w: int, h: int) -> np.ndarray:
    return back(w, h) if spec == 'b' else tile(spec, w, h)


def paste_quad(base: np.ndarray, sprite: np.ndarray, quad, feather: int = 2) -> np.ndarray:
    """把 sprite 按四点透视贴进 base。quad = [(x,y)]×4，顺序 TL,TR,BR,BL。"""
    h, w = sprite.shape[:2]
    src = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    dst = np.float32(quad)
    m = cv2.getPerspectiveTransform(src, dst)
    out_h, out_w = base.shape[:2]
    warp = cv2.warpPerspective(sprite, m, (out_w, out_h), flags=cv2.INTER_LINEAR,
                               borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    mask = cv2.warpPerspective(np.full((h, w), 255, np.uint8), m, (out_w, out_h),
                               flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    a = (mask.astype(np.float32) / 255.0)[..., None]
    if feather:
        a = cv2.GaussianBlur(a, (feather * 2 + 1, feather * 2 + 1), 0)[..., None]
    return (base.astype(np.float32) * (1 - a) + warp.astype(np.float32) * a).astype(np.uint8)


def allspecs():
    return [c + str(i) for c in 'mps' for i in range(1, 10)] + ['z%d' % i for i in range(1, 8)]


def selftest(out: str) -> int:
    specs = allspecs() + ['b']
    tw, th, cols = 90, 120, 9
    rows = (len(specs) + cols - 1) // cols
    sheet = np.full((rows * (th + 26) + 10, cols * (tw + 8) + 8, 3), 250, np.uint8)
    for i, sp in enumerate(specs):
        r, c = divmod(i, cols)
        y, x = 6 + r * (th + 26), 4 + c * (tw + 8)
        sheet[y:y + th, x:x + tw] = make(sp, tw, th)
        cv2.putText(sheet, sp, (x + 6, y + th + 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (60, 60, 60),
                    1, cv2.LINE_AA)
    cv2.imwrite(out, sheet)
    print('牌面自检 → %s（%d 种）' % (out, len(specs)))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    p1 = sub.add_parser('sheet')
    p1.add_argument('--out', default='mahjong_tiles.png')
    p2 = sub.add_parser('paste')
    p2.add_argument('--base', required=True)
    p2.add_argument('--out', required=True)
    p2.add_argument('--tile', action='append', default=[])
    p2.add_argument('--quad', action='append', default=[],
                    help='8 个数：x1,y1,x2,y2,x3,y3,x4,y4（TL,TR,BR,BL）')
    p2.add_argument('--size', default='120x160', help='牌的原图尺寸 WxH')
    a = ap.parse_args()
    if a.cmd == 'sheet':
        return selftest(a.out)
    base = cv2.imread(a.base, cv2.IMREAD_COLOR)
    if base is None:
        raise SystemExit('读不到底图：%s' % a.base)
    sw, sh = [int(v) for v in a.size.lower().split('x')]
    if len(a.tile) != len(a.quad):
        raise SystemExit('--tile 与 --quad 数量要一致（%d vs %d）' % (len(a.tile), len(a.quad)))
    for sp, q in zip(a.tile, a.quad):
        pts = [(float(x), float(y)) for x, y in zip(q.split(',')[::2], q.split(',')[1::2])]
        if len(pts) != 4:
            raise SystemExit('--quad 要给 8 个数：%s' % q)
        base = paste_quad(base, make(sp, sw, sh), pts)
    cv2.imwrite(a.out, base)
    print('贴上 %d 张牌 → %s' % (len(a.tile), a.out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
