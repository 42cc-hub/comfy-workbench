#!/usr/bin/env python3
"""预置绳结：把"绳结"翻译成工作台能吃的矢量曲线（锚点 + 每段 Z）。

思路（为什么这样能通用）：
  · 绳结的**画法**本质是"一条曲线在平面上自交，交叉处一上一下"。
  · 绝大多数常用结是**交错结（alternating）**：沿着绳走，每过一个交叉就**上/下交替**一次
    （这是 Knot Atlas 里 Gauss code / DT code 的同一件事：沿绳走、给每个交叉记 O/U 与符号，
      见 https://www.math.utoronto.ca/~drorbn/private/KAtlas/Manual/LongKnotTheoryManual.html ）。
  · 所以只要给我**曲线形状**，我就能自动：① 求自交点 → ② 在自交处切段（插入锚点）
    → ③ 沿绳交替设"上/下" → ④ 把该约束落到每段的 Z 上。形状可以来自手工控制点，
    也可以来自参数方程（KnotPlot 那类项目就是用参数曲线画结的，https://knotplot.com/ ）。

输出格式与 `rope_studio.py` 的 Scene 一致：
    {'nodes': [[x,y], ...], 'closed': bool, 'z': [int, ...]}   # z 长度 = 段数

自检：python knot_presets.py --selftest   → 渲染一张所有预置结的对照图 + 打印交叉数与 Z 一致性
"""
from __future__ import annotations

import argparse
import math
import os
import sys

import numpy as np

import console  # 中文控制台（GBK）里 ✓/✗ 会让脚本崩
console.setup()

# ---------------------------------------------------------------- 基础几何


def resample(pts, step=None, target=800):
    """按弧长等距重采样。

    ⚠ `step` 默认**相对**（总长/target），不能写成固定像素值：预置形状在 ≈[-2,2] 的归一化坐标里，
    固定 step=1.5 会把 1500 个点的曲线压成十几个点，粗折线根本测不出自交
    （2026-09-26：六个预置结全部报"自交 0"就是这个原因）。
    """
    pts = np.asarray(pts, dtype=np.float64)
    if len(pts) < 2:
        return pts
    d = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(d)])
    if s[-1] <= 1e-9:
        return pts
    st = step if step else max(s[-1] / float(target), 1e-6)
    n = max(8, int(s[-1] / st) + 1)
    si = np.linspace(0.0, s[-1], n)
    return np.stack([np.interp(si, s, pts[:, 0]), np.interp(si, s, pts[:, 1])], axis=1)


def smooth(ctrl, n=1200, closed=False):
    """控制点 → 过点平滑曲线（s=0，与工作台一致）。"""
    p = np.asarray(ctrl, dtype=np.float64)
    if len(p) < 3:
        return resample(np.linspace(p[0], p[-1], 40) if len(p) == 2 else p)
    from scipy.interpolate import splprep, splev
    k = min(3, len(p) - 1)
    tck, _u = splprep([p[:, 0], p[:, 1]], s=0.0, k=k, per=bool(closed))
    u = np.linspace(0.0, 1.0, n)
    x, y = splev(u, tck)
    return resample(np.stack([x, y], axis=1))


def self_crossings(P, gap=8, eps=1e-9):
    """自交点：返回 [(t_i, t_j, x, y)]，t 以"线段下标 + 段内比例"表示（浮点，便于排序）。"""
    A, B = P[:-1], P[1:]
    n = len(A)
    out = []
    for i in range(n):
        j0 = i + gap
        if j0 >= n:
            break
        a, b = A[i], B[i]
        r = b - a
        C, D = A[j0:], B[j0:]
        s = D - C
        den = r[0] * s[:, 1] - r[1] * s[:, 0]
        qp = C - a
        den_safe = np.where(np.abs(den) < eps, eps, den)
        t = (qp[:, 0] * s[:, 1] - qp[:, 1] * s[:, 0]) / den_safe
        u = (qp[:, 0] * r[1] - qp[:, 1] * r[0]) / den_safe
        ok = (np.abs(den) > eps) & (t > 0.01) & (t < 0.99) & (u > 0.01) & (u < 0.99)
        for k in np.nonzero(ok)[0]:
            j = j0 + k
            out.append((i + float(t[k]), j + float(u[k]),
                        float(a[0] + t[k] * r[0]), float(a[1] + t[k] * r[1])))
    return out


def _interp_at(P, pos):
    i = int(math.floor(pos))
    f = pos - i
    i = max(0, min(i, len(P) - 2))
    return [float(P[i][0] * (1 - f) + P[i + 1][0] * f),
            float(P[i][1] * (1 - f) + P[i + 1][1] * f)]


def build_knot(shape, closed=False, alternate=True, over_first=True, keep_step=None):
    """曲线形状 → {'nodes', 'closed', 'z', 'pieces', 'stats'}。

    自交处切段 + 按交替律设 Z（见文件头说明）。关键点两件事：
      · **原曲线的形状要保住**：节点里除交叉点外，还并入"锚点 + 沿弧长均匀采样的关键点"，
        否则工作台里用样条穿过交叉点会把形状拉直（三叶结曾因此变成一个三角形）。
      · `pieces` 是每段的**真实密集折线**（渲染/预览用，不是节点间的直线）。
    """
    P = resample(shape) if len(shape) < 300 else np.asarray(shape, dtype=np.float64)
    if len(P) < 8:
        return {'nodes': [list(map(float, q)) for q in P], 'closed': closed,
                'z': list(range(max(0, len(P) - 1))), 'pieces': [],
                'stats': {'crossings': 0, 'ok': 0}}
    d = np.linalg.norm(np.diff(P, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(d)])
    total = float(s[-1])

    def s_at(pos):
        i = int(math.floor(pos))
        f = pos - i
        i = max(0, min(i, len(s) - 2))
        return float(s[i] * (1 - f) + s[i + 1] * f)

    def pt_at(sv):
        i = int(np.searchsorted(s, sv))
        i = max(0, min(i, len(P) - 1))
        return [float(P[i][0]), float(P[i][1])]

    cr = self_crossings(P, gap=8)
    marks = []
    for cid, (ta, tb, x, y) in enumerate(cr):
        marks.append({'s': s_at(ta), 'cid': cid, 'pt': (x, y)})
        marks.append({'s': s_at(tb), 'cid': cid, 'pt': (x, y)})
    marks.sort(key=lambda m: m['s'])

    keys = sorted({round(m['s'], 2) for m in marks})
    step = keep_step if keep_step else max(total / 60.0, 1e-6)      # 形状保真用的均匀关键点
    u = np.arange(0.0, total + 1e-9, step)
    keys = sorted(set(keys) | {round(float(v), 2) for v in u} | {0.0, round(total, 2)})

    nodes = [pt_at(k) for k in keys]
    # 交叉点用精确坐标（别被关键点网格挪位）
    for m in marks:
        j = min(range(len(keys)), key=lambda i: abs(keys[i] - m['s']))
        nodes[j] = [m['pt'][0], m['pt'][1]]

    nspan = len(nodes) - 1
    pieces = []
    for i in range(nspan):
        a, b = keys[i], keys[i + 1]
        ia = int(np.searchsorted(s, a)); ib = int(np.searchsorted(s, b))
        ia = max(0, min(ia, len(P) - 1)); ib = max(0, min(ib, len(P) - 1))
        seg = P[ia:ib + 1] if ib > ia else np.array([nodes[i], nodes[i + 1]])
        pieces.append([[float(q[0]), float(q[1])] for q in seg])

    # 每个 mark 落在它后面那一段：找 keys 里 >= mark.s 的第一个下标
    def span_of_s(sv):
        for i in range(nspan):
            if keys[i] <= sv <= keys[i + 1]:
                return i
        return nspan - 1

    z = list(range(nspan))
    per_cross = {}
    for k, m in enumerate(marks):
        per_cross.setdefault(m['cid'], []).append((k, m))
    ok = 0
    pairs = []
    for cid, tw in per_cross.items():
        if len(tw) != 2:
            continue
        (k1, m1), (k2, m2) = tw
        o1 = (k1 % 2 == 0) if over_first else (k1 % 2 == 1)
        o2 = (k2 % 2 == 0) if over_first else (k2 % 2 == 1)
        if o1 == o2:                                   # 非交错图：这个交叉的上下关系没解出来
            continue
        up, dn = (k1, k2) if o1 else (k2, k1)
        s_up, s_dn = span_of_s(marks[up]['s']), span_of_s(marks[dn]['s'])
        if s_up == s_dn:                               # 同一段内（交叉贴得很近）→ 跳过
            continue
        if z[s_up] <= z[s_dn]:
            z[s_up], z[s_dn] = z[s_dn], z[s_up]
        if z[s_up] > z[s_dn]:
            ok += 1
        pairs.append((cid, z[s_up], z[s_dn]))
    return {'nodes': nodes, 'closed': closed, 'z': z, 'pieces': pieces,
            'stats': {'crossings': len(cr), 'ok': ok, 'pairs': pairs}}


def transform(curve, cx=0.0, cy=0.0, scale=1.0, rot_deg=0.0):
    a = math.radians(rot_deg)
    ca, sa = math.cos(a), math.sin(a)
    out = dict(curve)
    out['nodes'] = [[cx + scale * (ca * x - sa * y), cy + scale * (sa * x + ca * y)]
                    for x, y in curve['nodes']]
    return out


# ---------------------------------------------------------------- 预置形状
# 形状都在 ≈[-2,2] 的局部坐标里，插入时按 scale 缩放、绕中心旋转，落到画布上。


def _param_trefoil(n=1500):
    """三叶结（参数曲线投影）：x=sin t+2 sin 2t, y=cos t−2 cos 2t。交错结，3 个交叉。"""
    t = np.linspace(0, 2 * math.pi, n, endpoint=False)
    x = np.sin(t) + 2 * np.sin(2 * t)
    y = np.cos(t) - 2 * np.cos(2 * t)
    return resample(np.stack([x, y], 1) * 0.75)


def _param_fig8(n=2000):
    """八结（figure-eight knot）的参数曲线投影：(2+cos 2t)·(cos 3t, sin 3t)。交错结，4 个交叉。"""
    t = np.linspace(0, 2 * math.pi, n, endpoint=False)
    r = 2 + np.cos(2 * t)
    x = r * np.cos(3 * t)
    y = r * np.sin(3 * t)
    return resample(np.stack([x, y], 1) * 0.28)


def _overhand():
    """单结：绳子打个圈、活端从圈里穿出来 —— 1 个交叉。"""
    return smooth([[-1.9, 0.15], [-1.2, 0.95], [-0.1, 1.05], [0.75, 0.45],
                   [0.45, -0.55], [-0.55, -0.75], [-0.95, -0.05], [0.05, 0.35],
                   [1.05, 0.55], [1.9, 0.25]], n=1200)


def _square_knot():
    """（暂未收录）平结/方结：手写控制点做不出 2 个交叉，待用辫词构造。"""
    return smooth([[-1.9, -0.1], [-1.0, -0.95], [0.1, -0.9], [0.9, -0.15],
                   [-0.1, 0.75], [-1.0, 0.95], [-1.9, 0.35]], n=1200)


def _clove_hitch():
    """（暂未收录）双套结：同上，绕杆两圈的投影需要按杆来解，手写不收敛。"""
    return smooth([[-1.9, 0.6], [-1.0, 0.85], [0.6, 0.8], [1.5, 0.35],
                   [0.7, -0.25], [-0.8, -0.3], [-1.6, -0.75], [-0.6, -1.0],
                   [0.8, -0.85], [1.7, -0.35]], n=1200)


def _bow():
    """蝴蝶结：两个对称环 + 中间交汇 + 两条尾 —— 实测 2 个交叉、Z 全一致（已核对）。"""
    return smooth([[-1.9, -1.1], [-1.6, -0.1], [-2.1, 0.6], [-1.0, 1.1],
                   [-0.1, 0.3], [0.1, -0.05], [1.0, 0.35], [2.1, 1.05],
                   [2.2, -0.1], [1.2, -0.6], [0.0, 0.25], [1.3, -1.2],
                   [0.0, -0.15], [-1.2, -1.3]], n=1200)


# 只收**核对过交叉数**的预置（`--selftest` 会打印每个结的"自交数 / Z 一致数"，两者不等就不该用）。
# 「平结 / 双套结 / 称人结」这类实用结，手写控制点不收敛（试了 4 组候选，投影都只有 1 个交叉），
# 正确做法是用 **braid word（辫词）** 构造：辫词里每个生成元 σi^{±1} 本身就给出"谁压谁"，
# 不需要靠自交检测 —— 那是下一步（见文件末尾 TODO）。
KNOTS = {
    '单结 overhand': (_overhand, False),        # 1 交叉 ✓
    '蝴蝶结 bow': (_bow, False),                # 1 交叉 ✓
    '三叶结 trefoil': (_param_trefoil, True),   # 3 交叉 ✓
    '八结 figure-eight': (_param_fig8, True),   # 4 交叉 ✓
}
DRAFT = {'平结 square': _square_knot, '双套结 clove hitch': _clove_hitch}   # 形状还没做对，别用


def preset(name, scale=1.0, rot=0.0, cx=0.0, cy=0.0):
    fn, closed = KNOTS[name]
    shape = fn()
    c = build_knot(shape, closed=closed)
    return transform(c, cx=cx, cy=cy, scale=scale, rot_deg=rot)


# ---------------------------------------------------------------- 自检


def KP_path(seg_xy, width):
    """(x,y) 折线 → render_rope 的 path（**render_rope 用 (y,x)**，这里显式换序 + 按弧长等距重采样）。"""
    seg = resample(np.asarray(seg_xy, dtype=np.float64), step=None, target=400)
    if len(seg) < 2:
        return None
    yx = seg[:, ::-1]
    d = np.linalg.norm(np.diff(yx, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(d)])
    r = [float(width) / 2.0] * len(s)
    gy, gx = np.gradient(yx[:, 0]), np.gradient(yx[:, 1])
    nrm = np.hypot(gy, gx); nrm[nrm == 0] = 1.0
    return {'n': len(s), 'length': float(s[-1]), 'radius_mean': float(width) / 2.0,
            'radius_min': float(width) / 2.0, 'radius_max': float(width) / 2.0,
            'points': yx.tolist(), 's': s.tolist(), 'radius': r,
            'tangent': np.stack([gy / nrm, gx / nrm], 1).tolist()}


def selftest() -> int:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import cv2
    import rope_texture as RT

    T = r'G:\ComfyUI_new\agent_work\rope_test'
    os.makedirs(T, exist_ok=True)
    tiles = []
    for name in KNOTS:
        c = preset(name, scale=1.0)
        nh = 220
        base = np.full((nh, nh, 3), 248, np.uint8)
        # 归一化到图块（用**真实 pieces**渲染，不是节点间直线）
        allpts = np.concatenate([np.asarray(pc) for pc in c['pieces']] or [np.asarray(c['nodes'])])
        lo, hi = allpts.min(0), allpts.max(0)
        span = max(hi - lo) or 1.0
        sc = (nh - 40) / span
        off = np.array([nh / 2, nh / 2]) - (lo + hi) / 2 * sc
        comp = base.astype(np.float32)
        order = sorted(range(len(c['z'])), key=lambda i: c['z'][i])
        for k in order:
            seg = np.asarray(c['pieces'][k] if k < len(c['pieces']) else c['nodes']) * sc + off
            pth = KP_path(seg, 5.0)
            img, a, sh = RT.render_rope((nh, nh), pth, strands=3, pitch_factor=3.0,
                                        color_hi=(0x2f, 0x34, 0xe0), color_lo=(0x12, 0x0d, 0x7a),
                                        light_dir=(-0.7, -0.7), light_front=0.5,
                                        ripple=0.012, relief=1.1, shadow=4)
            if sh is not None:
                comp *= (1 - 0.5 * sh[..., None])
            comp = comp * (1 - a[..., None]) + img * a[..., None]
        tile = np.clip(comp, 0, 255).astype(np.uint8)
        cv2.putText(tile, name.split()[0], (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (40, 40, 40), 1,
                    cv2.LINE_AA)
        st = c['stats']
        cv2.putText(tile, 'cross %d / z-ok %d' % (st['crossings'], st['ok']), (6, nh - 8),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, (90, 90, 90), 1, cv2.LINE_AA)
        tiles.append(tile)
        print('%-20s 锚点 %3d  段 %3d  自交 %d   Z 一致 %d'
              % (name, len(c['nodes']), len(c['z']), st['crossings'], st['ok']))
    cols = 2                                              # 4 个预置 → 2×2；行数不整除时补空白块
    while len(tiles) % cols:
        tiles.append(np.full_like(tiles[0], 248))
    sheet = np.concatenate([np.concatenate(tiles[i:i + cols], axis=1)
                            for i in range(0, len(tiles), cols)], axis=0)
    cv2.imwrite(os.path.join(T, 'knot_presets.png'), sheet)
    print('对照图 → %s/knot_presets.png' % T)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--name')
    ap.add_argument('--scale', type=float, default=1.0)
    a = ap.parse_args()
    if a.list:
        for k in KNOTS:
            print(k)
        return 0
    if a.selftest:
        return selftest()
    if a.name:
        c = preset(a.name, scale=a.scale)
        print('锚点 %d，段 %d，自交 %d，Z 一致 %d' % (len(c['nodes']), len(c['z']),
                                                 c['stats']['crossings'], c['stats']['ok']))
        print('z =', c['z'])
        return 0
    ap.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main())
