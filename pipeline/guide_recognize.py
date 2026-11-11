#!/usr/bin/env python3
"""引导线 → 矢量绳（v2，按用户 2026-09-26 的澄清重写）。

**关键澄清（我第一版把黑白关系搞反了）**：
  · **黑线不是绳的描边，而是"分割线"；红才是绳**。
  · 多条绳并排/交叉时，黑线把红**切开**：每个红色连通块 = 一根绳的一段（自带方向与宽度）；
  · 层级关系是**画出来的**：压在上面的那段是**闭合的连续色块**，被压住的段在交叉处被**截断**。
    所以 Z 可以纯几何推出来，不需要人标：
      若 p、q 两段端头隔着一条黑线相对（端头朝向彼此），且把两端连起来的线段穿过了第三段 r 的红色，
      则 **r 压住了 p、q** ⇒ r > p、r > q。
  · 段本身是长条、有方向 ⇒ 纹理直接沿走向铺；打结/窄处后面再特殊处理。

产物：`rope_scene.json`（每段：锚点 + 逐点半径 + z）、`pieces.png`（分段着色，核对切得对不对）、
`recognition_debug.png`（绿/蓝交替 + 序号 + 层级，给人核对）、`recognized_rope.png`（按 z 铺纹理）。

用法：
    python guide_recognize.py 引导图.png --out-dir OUT [--step 45] [--min-area 300]
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rope_texture as RT           # noqa: E402
import rope_studio as RS            # noqa: E402


def rope_mask(img, sat_min=90, val_min=60, tol=16):
    """红（=绳身）：**主导色相族**的饱和像素。灰杆、白底、蓝虚线框都不会进来。"""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0].astype(np.int32), hsv[:, :, 1].astype(np.int32), hsv[:, :, 2].astype(np.int32)
    cand = (s >= sat_min) & (v >= val_min)
    if cand.sum() < 200:
        raise SystemExit('没找到饱和的绳色（--sat-min %d）' % sat_min)
    hist = np.bincount(h[cand].ravel(), minlength=180)
    peak = int(np.argmax(hist))
    lo, hi = (peak - tol) % 180, (peak + tol) % 180
    hue_ok = (h >= lo) & (h <= hi) if lo <= hi else ((h >= lo) | (h <= hi))
    return (cand & hue_ok).astype(np.uint8) * 255, peak


def separator_mask(img, dark_max=60, thin_max=3.0):
    """黑（=分割线）：**暗且细**的像素。

    ⚠ 只按亮度取会把灰杆的暗部一起算进来（实测 dark_max=90 时占 6.17%），
    于是"红 − 黑"什么都不剩（切出 0 段）。分割线是细线，所以再加"细"这个条件。
    """
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    dark = (g <= dark_max).astype(np.uint8) * 255
    if thin_max > 0 and dark.any():
        dt = cv2.distanceTransform(dark, cv2.DIST_L2, 5)
        return ((dark > 0) & (dt <= thin_max)).astype(np.uint8) * 255
    return dark


def split_pieces(red, sep, min_area=300, cut_grow=1):
    """红 − 黑（略微膨胀）→ 连通块 = 每根绳的一段。"""
    cut = cv2.dilate(sep, np.ones((3, 3), np.uint8), iterations=max(1, cut_grow))
    m = cv2.bitwise_and(red, cv2.bitwise_not(cut))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, lab, stats, cent = cv2.connectedComponentsWithStats(m, 8)
    pieces = []
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] < min_area:
            continue
        pieces.append({'mask': (lab == i).astype(np.uint8) * 255,
                       'area': int(stats[i, cv2.CC_STAT_AREA]),
                       'centroid': (float(cent[i][0]), float(cent[i][1]))})
    return pieces


def piece_curves(piece, step=45.0, min_len=20):
    """一段 → 若干走线（一般是 1 条）：骨架中心线 + **逐点半径**（宽度跟着这一段走）。"""
    dist = cv2.distanceTransform(piece['mask'], cv2.DIST_L2, 5)
    info = RT.extract_path(piece['mask'] > 0, smooth=7, min_len=min_len, join_gap=10.0)
    out = []
    for p in info['paths']:
        pts = np.asarray(p['points'], dtype=np.float64)         # (y, x)
        xy = pts[:, ::-1]
        d = np.linalg.norm(np.diff(xy, axis=0), axis=1)
        s = np.concatenate([[0.0], np.cumsum(d)])
        if s[-1] < 4:
            continue
        k = max(2, int(round(s[-1] / step)) + 1)
        si = np.linspace(0, s[-1], k)
        nodes, radii = [], []
        for t in si:
            x = float(np.interp(t, s, xy[:, 0])); y = float(np.interp(t, s, xy[:, 1]))
            nodes.append([x, y])
            radii.append(max(2.0, float(dist[int(round(y)), int(round(x))])))
        cap = max(4.0, 1.6 * float(np.median(radii)))
        radii = [min(r, cap) for r in radii]
        out.append({'nodes': nodes, 'closed': False,
                    'width': int(max(2, round(2 * float(np.median(radii))))),
                    'radii': radii, 'z': 0, 'pieces': [piece]})
    return out


def _end_info(c):
    p = np.asarray(c['nodes'], dtype=np.float64)
    d0, d1 = p[0] - p[1], p[-1] - p[-2]
    return {'start': p[0], 'end': p[-1],
            'dir0': d0 / (np.linalg.norm(d0) + 1e-6),
            'dir1': d1 / (np.linalg.norm(d1) + 1e-6),
            'w': max(4.0, float(c['width']))}


def infer_z(curves, shape, max_gap_factor=2.8):
    """按"截断关系"推层级：p、q 端头相对，且连线中段落在 r 的红色里 ⇒ r > p、r > q。

    这正是用户画里的语义：被压住的段被黑线**截断**，压住它的那段是**连续色块**。
    """
    n = len(curves)
    if n == 0:
        return []
    ends = [_end_info(c) for c in curves]
    masks = []
    for c in curves:
        m = np.zeros(shape, np.uint8)
        for pc in c['pieces']:
            m = cv2.bitwise_or(m, pc['mask'])
        masks.append(m)
    rel = []                                   # (上, 下)
    for i in range(n):
        for j in range(i + 1, n):
            wi = 0.5 * (ends[i]['w'] + ends[j]['w'])
            best = None
            for key_i, dkey_i in (('start', 'dir0'), ('end', 'dir1')):
                for key_j, dkey_j in (('start', 'dir0'), ('end', 'dir1')):
                    a, b = ends[i][key_i], ends[j][key_j]
                    gap = float(np.linalg.norm(a - b))
                    if gap > max_gap_factor * wi or gap < 1e-6:
                        continue
                    v = (b - a) / gap
                    if float(ends[i][dkey_i] @ v) > -0.15:      # i 在 a 处应朝外指向 b
                        continue
                    if float(ends[j][dkey_j] @ v) < 0.15:       # j 在 b 处应朝外指向 a
                        continue
                    if best is None or gap < best[0]:
                        best = (gap, a, b)
            if best is None:
                continue
            _g, a, b = best
            for t in (0.3, 0.4, 0.5, 0.6, 0.7):
                q = a * (1 - t) + b * t
                xi, yi = int(round(q[0])), int(round(q[1]))
                if not (0 <= yi < shape[0] and 0 <= xi < shape[1]):
                    continue
                for r in range(n):
                    if r in (i, j):
                        continue
                    if masks[r][yi, xi] > 0:
                        rel.append((r, i)); rel.append((r, j))
    z = [0] * n
    for _ in range(n + 2):                     # 迭代到收敛：a>b>c 要能传播
        changed = False
        for up, dn in rel:
            if z[up] <= z[dn]:
                z[up] = z[dn] + 1
                changed = True
        if not changed:
            break
    return z


def recognize(img_path, out_dir, step=45.0, min_area=120, sat_min=90, dark_max=60,
              light_dir=(-0.7, -0.7)):
    img = cv2.imread(img_path, cv2.IMREAD_COLOR)
    if img is None:
        raise SystemExit('读不到图：%s' % img_path)
    red, hue = rope_mask(img, sat_min=sat_min)
    sep = separator_mask(img, dark_max=dark_max)
    print('绳身（红）%.2f%%（主导色相 ≈ %d）；分割线（黑）%.2f%%'
          % (100 * (red > 0).mean(), hue, 100 * (sep > 0).mean()))
    pieces = split_pieces(red, sep, min_area=min_area)
    print('黑线把红切成 %d 段（每段 = 一根绳的一段）' % len(pieces))

    curves = []
    for pi, pc in enumerate(pieces):
        cs = piece_curves(pc, step=step)
        for c in cs:
            curves.append(c)
        if cs:
            c0 = cs[0]
            nodes = np.asarray(c0['nodes'])
            print('  段#%2d 面积 %6d → %d 条走线，宽中位 %3d px，长 %6.0f px'
                  % (pi, pc['area'], len(cs), c0['width'],
                     float(np.linalg.norm(np.diff(nodes, axis=0), axis=1).sum())))
    if not curves:
        raise SystemExit('没切出任何段：检查 --min-area / --sat-min')

    z = infer_z(curves, img.shape[:2])
    # 迭代出来的是"能比大小"的偏序值，可能虚高（出现过 31/32）→ 压成 0..k 的连续排名
    ranks = {v: r for r, v in enumerate(sorted(set(z)))}
    z = [ranks[v] for v in z]
    order = sorted(range(len(curves)), key=lambda i: (z[i], i))
    base = 0
    for i in order:                              # 段内 z 按沿线先后递增（后段压前段）
        c = curves[i]
        c['z'] = [base + k for k in range(len(c['nodes']) - 1)]
        base += len(c['z'])
    print('层级（z 越大越在上）：%s' % [(i, z[i]) for i in order])

    os.makedirs(out_dir, exist_ok=True)
    scene = {'base': img_path, 'size': [int(img.shape[1]), int(img.shape[0])],
             'curves': [{'nodes': c['nodes'], 'width': c['width'], 'radii': c['radii'],
                         'closed': False, 'z': c['z']} for c in curves]}
    json.dump(scene, open(os.path.join(out_dir, 'rope_scene.json'), 'w', encoding='utf-8'),
              indent=1, ensure_ascii=False)

    rng = np.random.RandomState(7)
    colors = rng.randint(70, 255, size=(max(1, len(pieces)), 3))
    pm = np.zeros_like(img)
    for pi, pc in enumerate(pieces):
        pm[pc['mask'] > 0] = colors[pi]
    cv2.imwrite(os.path.join(out_dir, 'pieces.png'), pm)

    dbg = cv2.addWeighted(img, 0.3, np.full_like(img, 255), 0.7, 0)
    for i, c in enumerate(curves):
        col = (60, 220, 60) if i % 2 == 0 else (230, 120, 40)      # 绿 / 蓝
        dense = RS.curve_dense(c)
        cv2.polylines(dbg, [np.round(dense).astype(np.int32).reshape(-1, 1, 2)], False, col, 3,
                      cv2.LINE_AA)
        for q in np.round(np.asarray(c['nodes'])).astype(int):
            cv2.circle(dbg, (int(q[0]), int(q[1])), 4, (255, 255, 255), -1)
            cv2.circle(dbg, (int(q[0]), int(q[1])), 5, col, 1)
        p0 = np.round(np.asarray(c['nodes'])[0]).astype(int)
        cv2.putText(dbg, '%d(z%d)' % (i, z[i]), (int(p0[0]) + 6, int(p0[1]) - 8),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, col, 2, cv2.LINE_AA)
    cv2.imwrite(os.path.join(out_dir, 'recognition_debug.png'), dbg)

    comp = img.astype(np.float32)
    h, w = img.shape[:2]
    # **覆盖率下限**：用户画的红块就是"必须被铺满"的范围。纹理自带 alpha 只会更小，
    # 所以最后取 max(纹理 alpha, 红块羽化遮罩)，缺的地方用绳的中间色补齐 ⇒ 保证完全覆盖。
    mid_col = np.array([(0x2f + 0x12) / 2, (0x34 + 0x0d) / 2, (0xe0 + 0x7a) / 2], np.float32)
    alpha_acc = np.zeros((h, w), np.float32)
    for _z0, i in sorted([(c['z'][0], i) for i, c in enumerate(curves) if c['z']]):
        c = curves[i]
        path = RS.path_from_curve(c, grow=1.5, extend_ends=True)
        if path is None:
            continue
        img1, a1, sh1 = RT.render_rope((h, w), path, strands=3, pitch_factor=3.0,
                                       color_hi=(0x2f, 0x34, 0xe0), color_lo=(0x12, 0x0d, 0x7a),
                                       light_dir=light_dir, light_front=0.5,
                                       ripple=0.012, relief=1.1, shadow=6)
        cov = np.zeros((h, w), np.uint8)
        for pc in c['pieces']:
            cov = cv2.bitwise_or(cov, pc['mask'])
        cov_a = cv2.GaussianBlur(cov, (5, 5), 0).astype(np.float32) / 255.0
        need = cov_a > a1
        img1 = np.where(need[..., None], mid_col[None, None, :], img1)
        a1 = np.maximum(a1, cov_a)
        if sh1 is not None:
            comp *= (1 - 0.55 * sh1[..., None])
        comp = comp * (1 - a1[..., None]) + img1 * a1[..., None]
        alpha_acc = np.maximum(alpha_acc, a1)
    cv2.imwrite(os.path.join(out_dir, 'recognized_alpha.png'),
                np.clip(alpha_acc * 255, 0, 255).astype(np.uint8))
    cv2.imwrite(os.path.join(out_dir, 'recognized_rope.png'),
                np.clip(comp, 0, 255).astype(np.uint8))
    # 覆盖率自检：画的红块必须被铺满
    body = (red > 0) & (sep == 0)
    covered = alpha_acc > 0.5
    if body.sum():
        miss = (body & ~covered).sum()
        print('覆盖率自检：红块 %d px，未盖住 %d px（%.2f%%，多为核心以外的抗锯齿边）'
              % (body.sum(), miss, 100.0 * miss / body.sum()))
    print('产物 → pieces.png / recognition_debug.png（绿蓝+序号+层级）/ '
          'recognized_rope.png / recognized_alpha.png / rope_scene.json')
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('src')
    ap.add_argument('--out-dir', required=True)
    ap.add_argument('--step', type=float, default=45.0)
    ap.add_argument('--min-area', type=int, default=120)
    ap.add_argument('--sat-min', type=int, default=90)
    ap.add_argument('--dark-max', type=int, default=60)
    ap.add_argument('--light-dir', default='ul',
                    help='全局光照方向：预设 ul/u/ur/r/dr/d/dl/l，或 lx,ly（从绳子指向光源，'
                         'y 向下；数值要写成 --light-dir=-0.7,-0.7）')
    a = ap.parse_args()
    ld = RT.parse_light_dir(a.light_dir)
    return recognize(a.src, a.out_dir, a.step, a.min_area, a.sat_min, a.dark_max, ld)


if __name__ == '__main__':
    sys.exit(main())
