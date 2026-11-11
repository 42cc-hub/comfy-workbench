#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""链条纹理：沿一条走向画金属链（赛璐璐风）。

几何模型（2026-09-27 第三版 —— 前两版都不对，原因见下）：

* **所有链节是同一个平面长圆环**（外长 Lo、外宽 Wo、钢丝径 t），长轴永远沿链条切线。
* 相邻链节**绕链条切线转 90°**，再加一个统一视角倾角 `--tilt`（模拟"不是正对着看"）：
  一节差不多躺在画面平面里（看到近似完整的椭圆环），下一节差不多垂直于画面平面
  （投影成一根窄条，内孔只剩一条缝）。
* **渲染用 z-buffer，不用画家算法。** 每个链节建成三维管（平面长圆环的中心线 + 半径 t/2
  的扫掠球），正交投影逐像素求最近交点：射线沿 z，先求像素到中心线段的最近点 (s, d)，
  再取 z = z_center − sqrt(ρ²−d²)、法线 = 交点方向。谁近谁可见，**遮挡关系是算出来的，
  不是排出来的**。

为什么必须这样：前两版用 2D 画家算法（把侧看那节拆成"远侧钢丝/近侧钢丝"分三趟画），
用户取剖面一看就知道是错的 —— 单环剖面 ABCDCBA（A 外径/B 实体/C 内径/D 内孔），
真正扣上的两环剖面应当是 A1B1C1D1A2B2C2C1B1A1D2C2B2（两环的实体交替出现 1、2、1、2），
而画家算法画出来的是 A1B1C1D1C1B1A1 + A2B2C2D2C2B2A2 —— **两个环各画一整个圈，
只是前后叠着，没有互穿**。链环互穿是三维拓扑，2D 排序无论怎么分配 z-order 都只能得到
"某个环整体在前"。本文件里 `gauss_linking_number()` 就是用来判定这一点的：
相邻两环中心线的链接数 |Lk| = 1 才算真扣上（旧版 2D 画法 = 0）。

走向从 rope_texture.py path 抽出来的 rope_path.json 读（points 是 (y, x)，和那边一致）。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

import cv2
import numpy as np


# ---------------------------------------------------------------- 走向

def load_path(json_path: str, scale: float = 1.0):
    """读 rope_path.json → [(pts(N,2) y,x, s(N), tg(N,2), r(N))]。"""
    with open(json_path, 'r', encoding='utf-8') as f:
        d = json.load(f)
    out = []
    for p in d.get('paths', []):
        pts = np.asarray(p['points'], dtype=np.float64) * scale
        s = np.asarray(p['s'], dtype=np.float64) * scale
        tg = np.asarray(p['tangent'], dtype=np.float64)
        n = np.hypot(tg[:, 0], tg[:, 1])
        tg = tg / np.maximum(n[:, None], 1e-9)
        r = np.asarray(p.get('radius', np.full(len(pts), 11.0)), dtype=np.float64) * scale
        out.append((pts, s, tg, r))
    return out


def make_path(pts_xy, radius=12.0, spacing=1.0):
    """从一串 (x, y) 折点造一条走向（空白画布测试用，不经过 rope_texture）。"""
    p = np.asarray(pts_xy, dtype=np.float64)
    d = np.hypot(*np.diff(p, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(d)])
    n = max(2, int(s[-1] / spacing) + 1)
    ss = np.linspace(0, s[-1], n)
    x = np.interp(ss, s, p[:, 0])
    y = np.interp(ss, s, p[:, 1])
    pts = np.stack([y, x], axis=1)
    tg = np.gradient(pts, axis=0)
    tg = tg / np.maximum(np.hypot(tg[:, 0], tg[:, 1])[:, None], 1e-9)
    return (pts, ss, tg, np.full(n, float(radius)))


def stitch(paths, gap: float = 40.0):
    """把手涂出来的多段走向接成一条链（人画一笔常断成几段）。"""
    segs = [(pts.copy(), s.copy(), tg.copy(), r.copy()) for pts, s, tg, r in paths if len(pts) > 1]
    while len(segs) > 1:
        best = None
        for i in range(len(segs)):
            for j in range(i + 1, len(segs)):
                for ei in (0, 1):
                    for ej in (0, 1):
                        a = segs[i][0][-1 if ei else 0]
                        b = segs[j][0][-1 if ej else 0]
                        d = float(np.hypot(*(a - b)))
                        if best is None or d < best[0]:
                            best = (d, i, j, ei, ej)
        d, i, j, ei, ej = best
        if d > gap:
            break
        A, B = segs[i], segs[j]
        # 选中的端点是 a（A 的）和 b（B 的）：把 A 摆成"以 a 结尾"、B 摆成"以 b 开头"再首尾相接。
        # 这里曾经写反过：整条链先跑到一端、又跳回另一端再跑一遍，画出来是两条并排的链子。
        if not ei:
            A = (A[0][::-1], A[1][-1] - A[1][::-1], -A[2][::-1], A[3][::-1])
        if ej:
            B = (B[0][::-1], B[1][-1] - B[1][::-1], -B[2][::-1], B[3][::-1])
        pts = np.vstack([A[0][:-1], B[0]])
        s = np.concatenate([A[1][:-1], B[1] + A[1][-1]])
        tg = np.vstack([A[2][:-1], B[2]])
        r = np.concatenate([A[3][:-1], B[3]])
        rest = [segs[k] for k in range(len(segs)) if k not in (i, j)]
        segs = rest + [(pts, s, tg, r)]
    segs.sort(key=lambda x: -x[1][-1])
    return segs


def smooth_path(pts, s, tg, r, win):
    """按窗口平滑走向（手涂的线是抖的、拼接处还有台阶）。"""
    k = int(max(1, round(win))) | 1
    if k < 3 or len(pts) < k + 2:
        return pts, s, tg, r
    pad = k // 2
    ker = np.ones(k) / k
    out = np.empty_like(pts)
    for c in (0, 1):
        out[:, c] = np.convolve(np.pad(pts[:, c], pad, mode='edge'), ker, mode='valid')
    d = np.maximum(np.hypot(*np.diff(out, axis=0).T), 1e-6)
    s2 = np.concatenate([[0.0], np.cumsum(d)])
    t = np.gradient(out, axis=0)
    n = np.maximum(np.hypot(t[:, 0], t[:, 1]), 1e-9)
    return out, s2, t / n[:, None], r


def sample(pts, s, tg, ss):
    """按弧长取样：返回 (pos(n,2) y,x, tan(n,2) 其中 tan 是 (dy,dx))。"""
    ss = np.clip(ss, 0.0, s[-1])
    py = np.interp(ss, s, pts[:, 0])
    px = np.interp(ss, s, pts[:, 1])
    ty = np.interp(ss, s, tg[:, 0])
    tx = np.interp(ss, s, tg[:, 1])
    n = np.maximum(np.hypot(ty, tx), 1e-9)
    return np.stack([py, px], axis=1), np.stack([ty / n, tx / n], axis=1)


# ---------------------------------------------------------------- 环与拓扑

def ring_centerline_2d(Lo, Wo, t, spacing):
    """长圆环的**中心线**（局部 x=长轴，y=短轴），闭合，按弧长等距重采样。"""
    r = max((Wo - t) * 0.5, 0.4)             # 中心线半径（外宽 = 2r + t）
    h = max(Lo * 0.5 - Wo * 0.5, 0.0)        # 中心线直段半长（外长 = 2h + 2r + t）
    n = 40
    parts = [np.stack([np.linspace(-h, h, n), np.full(n, r)], 1)]
    th = np.linspace(math.pi / 2, -math.pi / 2, n)
    parts.append(np.stack([h + r * np.cos(th), r * np.sin(th)], 1))
    parts.append(np.stack([np.linspace(h, -h, n), np.full(n, -r)], 1))
    th = np.linspace(-math.pi / 2, -1.5 * math.pi, n)
    parts.append(np.stack([-h + r * np.cos(th), r * np.sin(th)], 1))
    p = np.vstack(parts)
    p = np.vstack([p, p[:1]])
    d = np.maximum(np.hypot(*np.diff(p, axis=0).T), 1e-9)
    s = np.concatenate([[0.0], np.cumsum(d)])
    m = max(12, int(round(s[-1] / max(spacing, 0.5))))
    ss = np.linspace(0.0, s[-1], m, endpoint=False)
    x = np.interp(ss, s, p[:, 0])
    y = np.interp(ss, s, p[:, 1])
    return np.stack([x, y], 1)


def gauss_linking_number(A, B):
    """两条闭合三维折线的离散 Gauss 链接数：|Lk|≈1 = 真的扣在一起，≈0 = 只是叠着。

    这是判定"链环互穿"的硬指标：2D 画家算法画出来的链子逐对算出来是 0。
    """
    a0, a1 = A[:-1], A[1:]
    b0, b1 = B[:-1], B[1:]
    da, db = (a1 - a0), (b1 - b0)
    r = a0[:, None, :] - b0[None, :, :]
    dist = np.maximum(np.linalg.norm(r, axis=-1), 1e-9)
    num = np.cross(da[:, None, :], db[None, :, :]) * r
    return float((num.sum(-1) / dist ** 3).sum() / (4.0 * math.pi))


# ---------------------------------------------------------------- 渲染

FAR = 1.0e6        # 深度缓冲里的"空"值：用有限大数，减出来才不会出 NaN


def _min_filter(D, k):
    """方形窗口最小值（用腐蚀实现；D 里 1e6 表示"这像素没有东西"）。"""
    ker = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    return cv2.erode(D.astype(np.float32), ker)


def render_chain(shape, paths, width=0.0, width_scale=1.0, length_ratio=1.28, wire_ratio=0.31,
                 tilt_deg=12.0, pitch_ratio=0.0, phase=0.5, tones=None,
                 outline=(0x2b, 0x2e, 0x33), line=1.0, light_dir=(-0.85, -0.5), light_front=0.55,
                 cel=(0.34, 0.60, 0.86), line_face=0.34, occ_px=0.0, ao=0.35, ao_px=2,
                 feather=0.7, shadow=0, stitch_gap=40.0, smooth=1.5, taper=0.0,
                 max_links=400, report=False, owner_out=None, frames=None):
    """沿走向画链条（z-buffer 三维管线）。

    返回 (bgr 前景, alpha, 接触阴影 alpha, 信息 dict)。tones：暗→亮的 4 个 BGR 色。
    light_dir：屏幕方向（物体指向光源，y 向下）；light_front：光源偏观众一侧的分量 0..1。
    """
    h, w = shape
    if tones is None:
        tones = [(0x40, 0x44, 0x4a), (0x84, 0x8b, 0x94), (0xb8, 0xc0, 0xc9), (0xe6, 0xec, 0xf2)]

    segs = stitch(paths, gap=stitch_gap) if len(paths) > 1 else list(paths)
    img = np.zeros((h, w, 3), np.float32)
    alpha = np.zeros((h, w), np.float32)
    zbuf = np.full((h, w), FAR, np.float32)          # FAR = "这像素没有东西"
    nrm = np.zeros((h, w, 3), np.float32)

    lx, ly = float(light_dir[0]), float(light_dir[1])
    lz = float(np.clip(light_front, 0.0, 0.95))
    # 相机在 z = −∞ 朝 +z 看，所以"光源在观众这一侧"= −z 分量；法线的 z 分量朝观众为负。
    Lv = np.array([lx, ly, -lz], np.float32)
    Lv /= max(np.linalg.norm(Lv), 1e-9)
    tilt = math.radians(tilt_deg)

    rings = []            # 每条走向的 [(中心线(N,3), ...)]，期末做拓扑自检
    n_link_total = 0
    t_all = []

    if frames is None:
        frames = _link_frames(paths, width, width_scale, length_ratio, wire_ratio, tilt_deg,
                              pitch_ratio, phase, smooth, taper, max_links, stitch_gap)

    for (k, cy, cx, th, sc, Lo, Wo, t) in frames:
        cl = ring_centerline_2d(Lo, Wo, t, spacing=max(0.9, t * 0.5 / 2.5))
        u = np.array([math.cos(th), math.sin(th), 0.0])         # 切向＝长轴
        wv = np.array([-u[1], u[0], 0.0])                       # 画面内的法向
        nv = np.array([0.0, 0.0, 1.0])
        a = k * (math.pi / 2.0) + tilt                          # 绕**链条切线**转 90°
        e = math.cos(a) * wv + math.sin(a) * nv                 # 环平面内的短轴方向
        P = np.array([cx, cy, 0.0])
        C3 = P + (cl[:, 0] * sc)[:, None] * u + (cl[:, 1] * sc)[:, None] * e
        C3 = np.vstack([C3, C3[:1]])
        rings.append(C3)
        n_link_total += 1
        t_all.append(t)
        oid = n_link_total if owner_out is not None else 0
        _raster_tube(zbuf, nrm, alpha, C3, t * 0.5 * sc, feather,
                     owner=owner_out, oid=oid)

    # ---- 配色/后处理（共用的 _finish；只在链条包围盒里跑）
    if occ_px <= 0:                      # 0 = 按钢丝粗细自动（正交投影下深度差就是像素差）
        occ_px = max(1.5, 0.45 * (max(t_all) if t_all else 4.0))
    info = {'links': n_link_total}
    img = _finish(img, alpha, nrm * alpha[..., None], tones, Lv, cel, line, outline,
                  ao, ao_px, depth=zbuf, occ_px=occ_px)
    lk = []
    for i in range(len(rings) - 1):
        lk.append(abs(gauss_linking_number(rings[i], rings[i + 1])))
    if lk:
        info['lk_median'] = float(np.median(lk))
        info['lk_min'] = float(np.min(lk))
        info['lk_linked'] = int(sum(1 for v in lk if v > 0.5))
        info['lk_pairs'] = len(lk)
    if report:
        print('LK', ' '.join('%.2f' % v for v in lk))

    shadow_a = None
    if shadow:
        k = int(max(1, shadow)) | 1
        blur = cv2.GaussianBlur(alpha, (k * 2 + 1, k * 2 + 1), 0)
        oy = int(round(-ly / max(math.hypot(lx, ly), 1e-9) * max(1.0, shadow / 2.0)))
        ox = int(round(-lx / max(math.hypot(lx, ly), 1e-9) * max(1.0, shadow / 2.0)))
        sh = np.roll(np.roll(blur, oy, axis=0), ox, axis=1)
        shadow_a = np.clip(sh - alpha, 0, 1)
    return img, alpha, shadow_a, info


def _link_frames(paths, width, width_scale, length_ratio, wire_ratio, tilt_deg, pitch_ratio,
                 phase, smooth, taper, max_links, stitch_gap):
    """两个渲染器共用的摆放：返回 [(k, cy, cx, theta, sc, Lo, Wo, t)]。

    theta 是切向的屏幕角；相邻链节的差别只在"环平面绕切线转了 90°"，摆放完全一样。
    """
    segs = stitch(paths, gap=stitch_gap) if len(paths) > 1 else list(paths)
    frames = []
    for pts, s, tg, r in segs:
        if s[-1] < 4.0:
            continue
        Wo = 2.0 * max(width / 2.0 if width > 0 else float(np.median(r)), 2.0) * width_scale
        if smooth > 0:
            pts, s, tg, r = smooth_path(pts, s, tg, r, smooth * Wo)
        t = max(Wo * wire_ratio, 1.0)
        Lo = Wo * length_ratio
        pitch = pitch_ratio * Lo if pitch_ratio > 0 else max(Lo - 1.5 * t, 2.0)
        n_link = int((s[-1] - Lo * (1.0 - phase)) / pitch) + 1
        n_link = max(1, min(n_link, max_links))
        ss = Lo * (1.0 - phase) + np.arange(n_link) * pitch
        ss = ss[ss <= s[-1]]
        if len(ss) == 0:
            ss = np.array([s[-1] / 2.0])
        pos, tan = sample(pts, s, tg, ss)
        for k in range(len(ss)):
            th = math.atan2(tan[k, 0], tan[k, 1])          # 注意文件里 tangent 是 (dy,dx)
            sc = max(1.0 - taper * (ss[k] / max(s[-1], 1e-6)), 0.25)
            frames.append((k, pos[k, 0], pos[k, 1], th, sc, Lo, Wo, t))
    return frames


def _build_link_sprite(Lo, Wo, t, tilt_deg, face, feather, pad=3):
    """用 3D 光栅器渲一个"标准姿态"的链节（切向 = +x，中心在画布中心）。

    这就是用户说的**预置结构**：链节只有两种姿态（躺在画面平面里 / 绕切线转 90°），
    两种姿态各渲一次，之后沿走向只要旋转+平移贴上去即可。返回 (cov, nx, ny, nz, z, sh)：
    nx/ny/nz 是局部法线场，z 是可见面的深度（>0 = 远层，用来拆分前后两趟）。
    """
    W = int(math.ceil(Lo)) + 2 * pad + 4
    H = int(math.ceil(Wo)) + 2 * pad + 4
    zbuf = np.full((H, W), FAR, np.float32)
    nrm = np.zeros((H, W, 3), np.float32)
    alpha = np.zeros((H, W), np.float32)
    cl = ring_centerline_2d(Lo, Wo, t, spacing=max(0.9, t * 0.5 / 2.5))
    a = (0.0 if face else math.pi / 2.0) + math.radians(tilt_deg)
    e = np.array([0.0, math.cos(a), math.sin(a)])          # 局部 y = w(0,1,0)，z = n(0,0,1)
    P = np.array([W / 2.0 - 0.5, H / 2.0 - 0.5, 0.0])
    C3 = P + cl[:, 0][:, None] * np.array([1.0, 0.0, 0.0]) + cl[:, 1][:, None] * e
    C3 = np.vstack([C3, C3[:1]])
    _raster_tube(zbuf, nrm, alpha, C3, t * 0.5, feather)
    z = np.where(alpha > 0, zbuf, 0.0)
    near = ((z < 0) & (alpha > 0)).astype(np.float32)
    k = max(3, int(round(t * 0.5)) | 1)
    sh = cv2.GaussianBlur(cv2.dilate(near, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))),
                          (0, 0), max(t * 0.35, 1.0))
    return alpha, nrm[..., 0], nrm[..., 1], nrm[..., 2], z, sh


def render_chain_fast(shape, paths, width=0.0, width_scale=1.0, length_ratio=1.28,
                      wire_ratio=0.31, tilt_deg=12.0, pitch_ratio=0.0, phase=0.5, tones=None,
                      outline=(0x2b, 0x2e, 0x33), line=1.0, light_dir=(-0.85, -0.5),
                      light_front=0.55, cel=(0.34, 0.60, 0.86), occ_px=0.0, ao=0.35, ao_px=2,
                      contact=0.45, contact_px=2.0, feather=0.7, shadow=0, stitch_gap=40.0,
                      smooth=1.5, taper=0.0, max_links=400, report=False, _passes=(1, 1, 1),
                      _only=None, frames=None):
    """快速版：预置接头结构 + 固定 z 序，不做逐像素三维求交。

    两趟精灵 = 链节的两种姿态；两次贴图 = 一个链节的远层/近层。接头处"谁压谁"是**固定**的：
        ① 所有侧看链节的**远层** → ② 所有正看链节的整环 → ③ 所有侧看链节的**近层**（含接触阴影）
    位置/朝向/比例与 3D 版完全同源（共用 _link_frames），所以两者可以逐像素对拍。
    """
    h, w = shape
    if tones is None:
        tones = [(0x40, 0x44, 0x4a), (0x84, 0x8b, 0x94), (0xb8, 0xc0, 0xc9), (0xe6, 0xec, 0xf2)]
    if frames is None:
        frames = _link_frames(paths, width, width_scale, length_ratio, wire_ratio, tilt_deg,
                              pitch_ratio, phase, smooth, taper, max_links, stitch_gap)
    if not frames:
        return np.zeros((h, w, 3), np.float32), np.zeros((h, w), np.float32), None, {'links': 0}
    Lo, Wo, t = frames[0][5], frames[0][6], frames[0][7]
    sp_face = _build_link_sprite(Lo, Wo, t, tilt_deg, True, feather)
    sp_edge = _build_link_sprite(Lo, Wo, t, tilt_deg, False, feather)

    lx, ly = float(light_dir[0]), float(light_dir[1])
    lz = float(np.clip(light_front, 0.0, 0.95))
    Lv = np.array([lx, ly, -lz], np.float32)
    Lv /= max(np.linalg.norm(Lv), 1e-9)
    img = np.zeros((h, w, 3), np.float32)
    alpha = np.zeros((h, w), np.float32)
    nsum = np.zeros((h, w, 3), np.float32)          # 法线场累加（预乘覆盖率）—— 配色留到最后一趟
    shbuf = np.zeros((h, w), np.float32)
    owner = np.zeros((h, w), np.int32)              # 谁在这个像素上（用来找遮挡边）

    def blit(sp, cy, cx, th, sc, layer, shadow_pass, oid=0):
        cov, nx, ny, nz, z, sh = sp
        m = cov if layer == 'all' else np.where(z > 0, cov, 0.0) if layer == 'far' else np.where(z < 0, cov, 0.0)
        if m.max() <= 0:
            return
        hs, ws = m.shape
        csx, csy = ws / 2.0 - 0.5, hs / 2.0 - 0.5
        co, si = math.cos(th) * sc, math.sin(th) * sc
        S = np.array([[co, -si], [si, co]], np.float32)
        corners = np.array([[-csx, -csy], [ws - csx, -csy], [ws - csx, hs - csy], [-csx, hs - csy]], np.float32)
        pc = corners @ S.T
        pad = int(round(contact_px)) + 2 if shadow_pass else 2
        x0 = max(0, int(math.floor(cx + pc[:, 0].min())) - pad)
        x1 = min(w, int(math.ceil(cx + pc[:, 0].max())) + pad + 1)
        y0 = max(0, int(math.floor(cy + pc[:, 1].min())) - pad)
        y1 = min(h, int(math.ceil(cy + pc[:, 1].max())) + pad + 1)
        if x1 <= x0 or y1 <= y0:
            return
        ox, oy = (-lx * contact_px, -ly * contact_px) if shadow_pass else (0.0, 0.0)
        M = np.array([[co, -si, cx - x0 + ox - (co * csx - si * csy)],
                      [si, co, cy - y0 + oy - (si * csx + co * csy)]], np.float32)
        size = (x1 - x0, y1 - y0)

        def W_(ch):
            return cv2.warpAffine(ch, M, size, flags=cv2.INTER_LINEAR,
                                  borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        c = np.clip(W_(m), 0.0, 1.0)
        if c.max() <= 1e-4:
            return
        nxa, nya, nza = W_(nx * m), W_(ny * m), W_(nz * m)
        dd = np.maximum(c, 1e-6)
        NX, NY, NZ = nxa / dd, nya / dd, nza / dd
        # 局部法线旋到屏幕坐标（warp 只重采样数值，不会转方向）
        sx = (co / sc) * NX - (si / sc) * NY
        sy = (si / sc) * NX + (co / sc) * NY

        if shadow_pass and contact > 0:
            sm = np.clip(W_(sh), 0.0, 1.0) * (1.0 - c)
            img[y0:y1, x0:x1] *= (1.0 - contact * sm)[..., None]
            np.maximum(shbuf[y0:y1, x0:x1], sm, out=shbuf[y0:y1, x0:x1])

        dst = alpha[y0:y1, x0:x1]
        keep = dst * (1.0 - c)
        na = c + keep
        np.maximum(na, 1e-6, out=na)
        nd = nsum[y0:y1, x0:x1]
        nd *= keep[..., None]
        nd[..., 0] += sx * c
        nd[..., 1] += sy * c
        nd[..., 2] += NZ * c
        alpha[y0:y1, x0:x1] = na
        ow = owner[y0:y1, x0:x1]
        ow[c > 0.5] = oid

    for gi, (k, cy, cx, th, sc, _Lo, _Wo, _t) in enumerate(frames):    # ① 侧看链节的远层
        if k % 2 and _passes[0] and (_only is None or gi in _only):
            blit(sp_edge, cy, cx, th, sc, 'far', False, gi + 1)
    for gi, (k, cy, cx, th, sc, _Lo, _Wo, _t) in enumerate(frames):    # ② 正看链节的整环
        if not k % 2 and _passes[1] and (_only is None or gi in _only):
            blit(sp_face, cy, cx, th, sc, 'all', False, gi + 1)
    for gi, (k, cy, cx, th, sc, _Lo, _Wo, _t) in enumerate(frames):    # ③ 侧看链节的近层 + 接触阴影
        if k % 2 and _passes[2] and (_only is None or gi in _only):
            blit(sp_edge, cy, cx, th, sc, 'near', True, gi + 1)

    m8 = (alpha > 0.5).astype(np.uint8)
    img = _finish(img, alpha, nsum, tones, Lv, cel, line, outline, ao, ao_px,
                  shbuf=shbuf, owner=owner)

    # 拓扑自检（与 3D 版同一套中心线，链接数必须一致）
    info = {'links': len(frames)}
    rings = [_link_centerline3(f, tilt_deg) for f in frames]
    lk = [abs(gauss_linking_number(rings[i], rings[i + 1])) for i in range(len(rings) - 1)]
    if lk:
        info['lk_median'] = float(np.median(lk))
        info['lk_min'] = float(np.min(lk))
        info['lk_linked'] = int(sum(1 for v in lk if v > 0.5))
        info['lk_pairs'] = len(lk)
    if report:
        print('LK', ' '.join('%.2f' % v for v in lk))

    shadow_a = None
    if shadow:
        kk = int(max(1, shadow)) | 1
        blur = cv2.GaussianBlur(alpha, (kk * 2 + 1, kk * 2 + 1), 0)
        nn_ = max(math.hypot(lx, ly), 1e-9)
        oy = int(round(-ly / nn_ * max(1.0, shadow / 2.0)))
        ox = int(round(-lx / nn_ * max(1.0, shadow / 2.0)))
        shadow_a = np.clip(np.roll(np.roll(blur, oy, axis=0), ox, axis=1) - alpha, 0, 1)
    return img, alpha, shadow_a, info


def _link_centerline3(frame, tilt_deg):
    """一个链节的三维中心线（拓扑自检用；与两个渲染器同一套摆放）。"""
    k, cy, cx, th, sc, Lo, Wo, t = frame
    u = np.array([math.cos(th), math.sin(th), 0.0])         # 切向 = 长轴
    wv = np.array([-u[1], u[0], 0.0])
    nv = np.array([0.0, 0.0, 1.0])
    a = k * (math.pi / 2.0) + math.radians(tilt_deg)        # 绕链条切线转 90°
    e = math.cos(a) * wv + math.sin(a) * nv
    cl = ring_centerline_2d(Lo, Wo, t, spacing=max(0.9, t * 0.5 / 2.5))
    P = np.array([cx, cy, 0.0])
    C3 = P + (cl[:, 0] * sc)[:, None] * u + (cl[:, 1] * sc)[:, None] * e
    return np.vstack([C3, C3[:1]])

def _finish(img, alpha, nsum, tones, Lv, cel, line, outline, ao, ao_px,
            shbuf=None, depth=None, owner=None, occ_px=1.5):
    """共用后处理：法线平滑 → 赛璐璐分级 → AO → 轮廓线（外轮廓 + 遮挡边）。

    **只在链条的包围盒里做**：整图 832×1216 上跑几次高斯/除法，即使链条只占 0.5% 也要 300 ms，
    这正是"3D 慢"的真正来源（不在光栅化上）。
    """
    ys, xs = np.nonzero(alpha > 0.02)
    if len(ys) == 0:
        return img
    pad = int(max(6, ao_px * 3, line * 4))
    y0, y1 = max(0, int(ys.min()) - pad), min(img.shape[0], int(ys.max()) + pad + 1)
    x0, x1 = max(0, int(xs.min()) - pad), min(img.shape[1], int(xs.max()) + pad + 1)
    A = alpha[y0:y1, x0:x1]
    m8 = (A > 0.5).astype(np.uint8)

    wsum = cv2.GaussianBlur(A, (0, 0), 0.7)
    N = np.dstack([cv2.GaussianBlur(nsum[y0:y1, x0:x1, c], (0, 0), 0.7) for c in range(3)])
    N /= np.maximum(wsum, 1e-5)[..., None]
    N /= np.maximum(np.sqrt((N * N).sum(-1, keepdims=True)), 1e-6)
    lam = np.clip(N[..., 0] * Lv[0] + N[..., 1] * Lv[1] + N[..., 2] * Lv[2], 0.0, 1.0)
    out = np.asarray(tones, np.float32)[np.digitize(0.26 + 0.74 * lam, cel)]

    occ = np.zeros_like(A, np.float32)
    if depth is not None:                          # 3D 版：AO 与遮挡线都从深度来
        D = np.where(m8 > 0, depth[y0:y1, x0:x1], FAR).astype(np.float32)
        dn = _min_filter(D, 2 * ao_px + 1)
        aom = np.clip((D - dn) / max(ao_px, 1.0), 0.0, 1.0) * m8
        occ = np.maximum(occ, ((m8 > 0) & ((D - _min_filter(D, 3)) > occ_px)).astype(np.float32))
    else:                                          # 快速版：AO 用接触阴影缓冲，遮挡边用"主人变了"
        aom = np.clip(shbuf[y0:y1, x0:x1], 0.0, 1.0) if shbuf is not None else np.zeros_like(A)
        if owner is not None:
            O = owner[y0:y1, x0:x1]
            ob = ((O != np.roll(O, 1, axis=0)) | (O != np.roll(O, 1, axis=1))) & (O > 0)
            occ = np.maximum(occ, ob.astype(np.float32))
        if shbuf is not None:
            occ = np.maximum(occ, ((m8 > 0) & (shbuf[y0:y1, x0:x1] > 0.45)).astype(np.float32))
    if ao > 0:
        out *= (1.0 - ao * cv2.GaussianBlur(aom, (0, 0), max(ao_px * 0.7, 0.5)))[..., None]

    k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    sil = (m8 & (1 - cv2.erode(m8, k3))).astype(np.float32)
    edge = cv2.GaussianBlur(np.clip(sil + occ, 0.0, 1.0), (0, 0), 0.5)
    edge = np.clip(edge * line, 0.0, 1.0)[..., None]
    oc = np.asarray(outline, np.float32)[None, None, :]
    img[y0:y1, x0:x1] = out * (1 - edge) + oc * edge
    return img


def hang_nodes(A, B, n_links, length, load=0.0, load_at=0.5):
    """自动悬挂：给两个挂点 A、B ＋ 链节数 N ＋ 链长 L，解出每个链节中心的位置。

    物理上链条不是光滑悬链线，而是**等长折线（索多边形 / funicular polygon）**：
    N 个链节 = N 个节点，相邻节点间距恰为节距 p（这样环环相扣是构造保证的，
    不用再靠"沿走向按弧长摆环"去凑）。节点位置由竖直方向的自重平衡唯一确定：

        未知量 (H, V0)：H＝水平张力（全程不变），V0＝第 0 段的竖直张力
        段方向 d_i = (H, V_i)/|(H, V_i)|，段长恒为 p
        V_{i+1} = V_i − 1（每段自重归一为 1，**屏幕 y 向下＝重力方向，所以是减**）
                  − 该节点上的集中载荷
        方程：走完 N−1 段恰好落到 B（两方程两未知量）

    解法用两层二分（都单调，比通用求解器稳，也不会跑到"折扇"那种非物理解）：
    外层二分 H 让末端 x 对上 B，内层二分 V0 让末端 y 对上 B。

    集中载荷很重要：真实场景里链子常常是"牵着脖子/挂锁"，那形状不是悬链线，
    而是两段悬链线在载荷点相接的 V；载荷越大越接近直线。
    `length` 是链条总长（≈ N·p），所以 p = length / N；两挂点间至少要拉得开
    (N−1)·p，否则报错。
    """
    A = np.asarray(A, dtype=np.float64)
    B = np.asarray(B, dtype=np.float64)
    n = int(n_links)
    if n < 2:
        raise ValueError('链节数至少 2')
    p = float(length) / n
    nseg = n - 1
    span = float(np.hypot(*(B - A)))
    if span > nseg * p + 1e-6:
        raise ValueError('链不够长：两挂点直线距离 %.1f px > (N−1)·p = %.1f px'
                         % (span, nseg * p))
    kload = int(round(float(load_at) * nseg)) if load > 0 else -1

    def walk(H, V0):
        pts = np.empty((n, 2))
        pts[0] = A
        P = A.copy()
        V = V0
        for i in range(nseg):
            d = np.array([H, V])
            d = d / max(math.hypot(d[0], d[1]), 1e-12)
            P = P + p * d
            pts[i + 1] = P
            V -= 1.0
            if i + 1 == kload:
                V -= float(load)
        return pts

    def v0_for_y(H, ytar):
        """内层：二分 V0 使末端 y 落到 ytar（末端 y 随 V0 单调）。"""
        lo = -(nseg + 2.0) * (1.0 + max(load, 0.0)) - abs(B[1] - A[1]) - 2.0
        hi = (nseg + 2.0) * (1.0 + max(load, 0.0)) + abs(B[1] - A[1]) + 2.0
        ylo, yhi = walk(H, lo)[-1, 1], walk(H, hi)[-1, 1]
        up = yhi < ylo                                # V0 变大 ⇒ 末端往上（y 变小）
        for _ in range(48):
            mid = 0.5 * (lo + hi)
            ym = walk(H, mid)[-1, 1]
            if (ym > ytar) == up:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)

    def end_x_for_H(H):
        return walk(H, v0_for_y(H, B[1]))[-1, 0]

    def solve_local(H0):
        """在 H0 附近二分（末端 x 单调）；返回 (H, V0, nodes) 或 None。"""
        lo, hi = H0 / 4.0, H0 * 4.0
        flo = end_x_for_H(lo) - B[0]
        fhi = end_x_for_H(hi) - B[0]
        if (flo > 0) == (fhi > 0):
            return None
        for _ in range(60):
            mid = math.sqrt(lo * hi)
            fm = end_x_for_H(mid) - B[0]
            if (fm > 0) == (flo > 0):
                lo, flo = mid, fm
            else:
                hi = mid
        H = math.sqrt(lo * hi)
        V0 = v0_for_y(H, B[1])
        return H, V0, walk(H, V0)

    def energy(nodes_):
        mid = 0.5 * (nodes_[:-1] + nodes_[1:])
        return float(mid[:, 1].sum()) + (float(load) * nodes_[kload, 1] if kload >= 0 else 0.0)

    scale = max(span, p, 1.0)
    got = None
    if load <= 0:
        # 自由悬挂：直接用连续悬链线解析解 + 按弧长等距取 N 个节点。
        # 实测与下面那套离散索多边形的垂度差 0.1%（N≥12），但快两个数量级 ⇒ 默认走这条。
        a_cat = _catenary_a(A, B, nseg * p)
        pts = catenary_points(A, B, nseg * p, n)
        V0 = a_cat * math.sinh(_catenary_u(A, B, a_cat)) / p
        got = (a_cat / p, V0, pts)
    if got is None:
        got = solve_local(scale / p * 3.0)
    if got is None:
        # 有集中载荷（形状不是单条悬链线）：扫 H 找所有根，**按势能选最小**
        # —— 只按"末端对上"取根会拿到对称 V / 折扇那类非最小能量解。
        hs = scale / p * np.logspace(-4, 4, 25)
        fs = [end_x_for_H(h) - B[0] for h in hs]
        cands = []
        for i in range(len(hs) - 1):
            if fs[i] == 0.0:
                cands.append(hs[i])
            elif (fs[i] > 0) != (fs[i + 1] > 0):
                cands.append(math.sqrt(hs[i] * hs[i + 1]))
        if not cands:
            cands = [math.sqrt(hs[0] * hs[-1])]
        best = None
        for Hc in cands:
            r = solve_local(Hc)
            if r is None:
                continue
            e = energy(r[2])
            if best is None or e < best[0]:
                best = (e, r)
        got = best[1] if best else None
    if got is None:
        raise ValueError('悬挂求解失败：检查链长/挂点（链长必须 > 两挂点直线距离）')
    H, V0, nodes = got
    seg = np.hypot(*np.diff(nodes, axis=0).T)
    resid = float(np.hypot(*(nodes[-1] - B)))
    return nodes, dict(pitch=p, load=float(load), load_node=int(kload), H=float(H), V0=float(V0),
                       seg_min=float(seg.min()), seg_max=float(seg.max()), resid=resid,
                       sag=float(nodes[:, 1].max() - min(A[1], B[1])))


def _catenary_u(A, B, a):
    """两点悬链线在 A 处的无量纲横坐标 u = (x_A − x_0)/a（开口向下＝屏幕里向下垂）。"""
    d = B[0] - A[0]
    dy = B[1] - A[1]
    s2 = math.sinh(d / (2.0 * a))
    return math.asinh(-dy / (2.0 * a * s2)) - d / (2.0 * a)


def _catenary_arc(A, B, a):
    """两点悬链线之间的弧长（连续模型，用作校验/初值）。

    用 sinh(u2) − sinh(u1) = 2·cosh((u1+u2)/2)·sinh((u2−u1)/2) 这个恒等式：
    直接相减在 a 很大（近直线）时两个 sinh 几乎相等，会灾难性抵消 —— 我第一版就是这么错的，
    结果解析垂度永远等于两端高差（＝解成了直线）。
    """
    d = B[0] - A[0]
    u = _catenary_u(A, B, a)
    return 2.0 * a * math.sinh(d / (2.0 * a)) * math.cosh(u + d / (2.0 * a))


def _catenary_a(A, B, S):
    """二分求悬链线参数 a，使两点间弧长 = S（a 越小垂得越深 ⇒ 弧长随 a 单调减）。"""
    lo, hi = 1e-4, 1e6
    for _ in range(200):
        mid = math.sqrt(lo * hi)
        if _catenary_arc(A, B, mid) > S:
            lo = mid
        else:
            hi = mid
    return math.sqrt(lo * hi)


def catenary_points(A, B, S, n):
    """连续悬链线（自由悬挂的解析解）：按弧长等距取 n 个点，供校验/画参考线用。"""
    a = _catenary_a(np.asarray(A, float), np.asarray(B, float), S)
    A = np.asarray(A, float)
    B = np.asarray(B, float)
    u = _catenary_u(A, B, a)
    x0 = A[0] - a * u
    y0 = A[1] + a * math.cosh(u)      # y = y0 − a·cosh(...)：屏幕 y 向下，取负号才"垂下去"
    sA = a * math.sinh(u)
    ss = np.linspace(0.0, S, n)
    sv = sA + ss
    x = x0 + a * np.arcsinh(sv / a)
    y = y0 - a * np.cosh((x - x0) / a)
    return np.stack([x, y], 1)


def _frames_from_nodes(nodes, Wo, t, tilt_deg, length_ratio=1.28):
    """节点（链节中心）→ 渲染器用的 frames：切向取前后节点的连线方向。"""
    n = len(nodes)
    tang = np.zeros_like(nodes)
    for i in range(n):
        a = nodes[max(i - 1, 0)]
        b = nodes[min(i + 1, n - 1)]
        v = b - a
        nv = np.hypot(*v)
        tang[i] = v / (nv if nv > 1e-9 else 1.0)
    Lo = Wo * length_ratio
    frames = []
    for i in range(n):
        th = math.atan2(tang[i, 1], tang[i, 0])       # 文件/渲染器统一用 (dx,dy) 角度
        frames.append((i, float(nodes[i, 1]), float(nodes[i, 0]), th, 1.0, Lo, Wo, t))
    return frames


def _raster_tube(zbuf, nrm, alpha, C3, rho, feather, owner=None, oid=0):
    """把一条三维中心线扫成的管光栅化进 z-buffer（逐段解析求交，谁近谁可见）。

    这里只写深度/法线/覆盖率，配色留到最后统一做 —— 法线可以轻微平滑一次，
    去掉"扫掠球分段"带来的条纹（赛璐璐的色阶边界会把这种噪声放大成锯齿）。
    """
    h, w = alpha.shape
    lo = C3[:-1]
    hi = C3[1:]
    for i in range(len(lo)):
        A, B = lo[i], hi[i]
        y0 = max(0, int(math.floor(min(A[1], B[1]) - rho)) - 2)
        y1 = min(h, int(math.ceil(max(A[1], B[1]) + rho)) + 3)
        x0 = max(0, int(math.floor(min(A[0], B[0]) - rho)) - 2)
        x1 = min(w, int(math.ceil(max(A[0], B[0]) + rho)) + 3)
        if y1 <= y0 or x1 <= x0:
            continue
        yy, xx = np.mgrid[y0:y1, x0:x1]
        X = xx + 0.5
        Y = yy + 0.5
        vx, vy = B[0] - A[0], B[1] - A[1]
        L2 = vx * vx + vy * vy
        if L2 < 1e-9:
            s = np.zeros_like(X)
        else:
            s = np.clip(((X - A[0]) * vx + (Y - A[1]) * vy) / L2, 0.0, 1.0)
        cx = A[0] + s * vx
        cy = A[1] + s * vy
        d = np.hypot(X - cx, Y - cy)
        hit = d <= rho + 0.75
        if not hit.any():
            continue
        zc = A[2] + s * (B[2] - A[2])
        zs = zc - np.sqrt(np.clip(rho * rho - d * d, 0.0, None))
        zt = zbuf[y0:y1, x0:x1]
        upd = hit & (zs < zt)
        if not upd.any():
            continue
        cov = np.clip((rho - d) / max(feather, 0.2) + 0.5, 0.0, 1.0)
        # 法线取"到轴线最短向量的垂直分量"—— 直接用逐球心方向的话，每个扫掠球交界处
        # 都有一道折痕（法线跳 ~20°），赛璐璐分级会把它放大成一身条纹。
        T3 = B - A
        T3 = T3 / max(float(np.linalg.norm(T3)), 1e-9)
        vx3 = X - cx
        vy3 = Y - cy
        vz3 = zs - zc
        dot = vx3 * T3[0] + vy3 * T3[1] + vz3 * T3[2]
        nx = vx3 - dot * T3[0]
        ny = vy3 - dot * T3[1]
        nz = vz3 - dot * T3[2]
        nl = np.maximum(np.sqrt(nx * nx + ny * ny + nz * nz), 1e-6)
        zt[upd] = zs[upd]
        alpha[y0:y1, x0:x1][upd] = cov[upd]
        nn = nrm[y0:y1, x0:x1]
        nn[..., 0][upd] = (nx / nl)[upd]
        nn[..., 1][upd] = (ny / nl)[upd]
        nn[..., 2][upd] = (nz / nl)[upd]
        if owner is not None:
            owner[y0:y1, x0:x1][upd] = oid


# ---------------------------------------------------------------- 输出

def save_all(out_dir, base_bgr, img_f, alpha, shadow_a=None, tag='chain'):
    os.makedirs(out_dir, exist_ok=True)
    cv2.imwrite(os.path.join(out_dir, tag + '_layer.png'),
                np.dstack([np.clip(img_f, 0, 255).astype(np.uint8),
                           np.clip(alpha * 255, 0, 255).astype(np.uint8)]))
    cv2.imwrite(os.path.join(out_dir, tag + '_mask.png'), np.clip(alpha * 255, 0, 255).astype(np.uint8))
    base = base_bgr.astype(np.float32)
    if shadow_a is not None:
        base = base * (1.0 - 0.55 * shadow_a[..., None])
    comp = base * (1 - alpha[..., None]) + img_f * alpha[..., None]
    comp8 = np.clip(comp, 0, 255).astype(np.uint8)
    cv2.imwrite(os.path.join(out_dir, tag + '_composite.png'), comp8)
    cv2.imwrite(os.path.join(out_dir, tag + '_ab.png'), np.concatenate([base_bgr, comp8], axis=1))
    return comp8


def hex2bgr(x):
    x = x.lstrip('#')
    return (int(x[4:6], 16), int(x[2:4], 16), int(x[0:2], 16))


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('render', help='沿走向画链条')
    p.add_argument('base')
    p.add_argument('--out-dir', required=True)
    p.add_argument('--path', default='', help='rope_path.json 走向（用 --hang 时不需要）')
    p.add_argument('--width', type=float, default=0.0, help='环外宽 px（0 = 按笔画宽度自动）')
    p.add_argument('--width-scale', type=float, default=1.0)
    p.add_argument('--length-ratio', type=float, default=1.28, help='环外长 / 环外宽（真链 ≈ 1.25）')
    p.add_argument('--wire-ratio', type=float, default=0.31, help='钢丝径 / 环外宽（真链 ≈ 0.3）')
    p.add_argument('--tilt', type=float, default=12.0,
                   help='统一视角倾角（度）：0 = 正对，侧看那节会退化成一根正条；12 左右能看到内孔缝')
    p.add_argument('--pitch-ratio', type=float, default=0.0,
                   help='节距 / 环外长；0 = 真链规则 节距 = 环外长 − 0.85×钢丝径（刚好扣上、略有间隙）')
    p.add_argument('--phase', type=float, default=0.5, help='首环位置 0..1')
    p.add_argument('--line', type=float, default=1.0, help='轮廓线强度 0..1.5')
    p.add_argument('--line-face', type=float, default=0.34, help='剪影线判据：|法线·视线| 小于它算剪影')
    p.add_argument('--occ-px', type=float, default=1.0, help='遮挡线判据：深度差超过它算遮挡边')
    p.add_argument('--ao', type=float, default=0.45, help='接触阴影（屏幕空间 AO）强度')
    p.add_argument('--ao-px', type=int, default=3)
    p.add_argument('--light-dir', default='-0.85,-0.5',
                   help='屏幕方向：从物体指向光源（y 向下）；写 --light-dir=-0.85,-0.5')
    p.add_argument('--light-front', type=float, default=0.55, help='光源偏观众一侧的分量 0..0.95')
    p.add_argument('--color-lo', default='4a4440', help='最暗色 RRGGBB')
    p.add_argument('--color-mid', default='948b84')
    p.add_argument('--color-lit', default='c9c0b8')
    p.add_argument('--color-hi', default='f2ece6')
    p.add_argument('--outline', default='332e2b')
    p.add_argument('--feather', type=float, default=0.7)
    p.add_argument('--shadow', type=int, default=0)
    p.add_argument('--stitch-gap', type=float, default=40.0)
    p.add_argument('--smooth', type=float, default=1.5,
                   help='走向平滑窗口 = smooth × 环宽（0 = 不平滑）')
    p.add_argument('--taper', type=float, default=0.0, help='沿走向收细（0..0.75）')
    p.add_argument('--scale', type=float, default=1.0, help='走向整体缩放（图层与底图不同尺寸时）')
    p.add_argument('--no-stitch', action='store_true', help='不要拼接，每段各自成链')
    p.add_argument('--hang', default='',
                   help='自动悬挂：两个挂点 x1,y1,x2,y2（＝首末链节中心）。给了它就忽略 --path 的走向，'
                        '形状由重力解出来（等长索多边形），配合 --links/--length 用')
    p.add_argument('--links', type=int, default=0, help='链节个数 N（悬挂模式必须给）')
    p.add_argument('--length', type=float, default=0.0,
                   help='链条总长 px（悬挂模式必须给；节距 p = length/N，链环大小由 p 反推）')
    p.add_argument('--load', type=float, default=0.0,
                   help='挂在链上的集中载荷，单位＝一节的重量（0＝自由悬挂；>0 出 V 形）')
    p.add_argument('--load-at', type=float, default=0.5, help='载荷位置 0..1（沿链节号的归一位置）')
    p.add_argument('--fast', action='store_true',
                   help='快速版：预置接头结构 + 固定 z 序（不做逐像素三维求交），比 3D 版快数倍')
    p.add_argument('--compare', action='store_true', help='同时跑两个版本并打印差异（验收用）')
    p.add_argument('--report', action='store_true', help='打印逐对链接数（拓扑自检）')
    a = ap.parse_args()

    base = cv2.imread(a.base, cv2.IMREAD_COLOR)
    if base is None:
        print('读不到底图', a.base, file=sys.stderr)
        return 2
    paths = load_path(a.path, scale=a.scale) if a.path else []
    if a.no_stitch:
        paths = [tuple(x) for x in paths]
    if not paths and not a.hang:
        print('要么给 --path（走向），要么给 --hang（自动悬挂）', file=sys.stderr)
        return 2
    tones = [hex2bgr(a.color_lo), hex2bgr(a.color_mid), hex2bgr(a.color_lit), hex2bgr(a.color_hi)]
    ld = tuple(float(v) for v in a.light_dir.split(','))
    kw = dict(width=a.width, width_scale=a.width_scale, length_ratio=a.length_ratio,
              wire_ratio=a.wire_ratio, tilt_deg=a.tilt, pitch_ratio=a.pitch_ratio, phase=a.phase,
              tones=tones, outline=hex2bgr(a.outline), line=a.line, light_dir=ld,
              light_front=a.light_front, ao=a.ao, ao_px=a.ao_px, feather=a.feather,
              shadow=a.shadow, stitch_gap=a.stitch_gap, smooth=a.smooth, taper=a.taper,
              report=a.report)
    frames = None
    hang_note = ''
    if a.hang:
        xy = [float(v) for v in a.hang.replace(' ', '').split(',')]
        if len(xy) != 4:
            print('--hang 要四个数：x1,y1,x2,y2', file=sys.stderr)
            return 2
        if a.links < 2 or a.length <= 0:
            print('悬挂模式要给 --links N 与 --length L（链条总长 px）', file=sys.stderr)
            return 2
        A = np.array([xy[0], xy[1]], float)
        B = np.array([xy[2], xy[3]], float)
        nodes, hinfo = hang_nodes(A, B, a.links, a.length, load=a.load, load_at=a.load_at)
        p = hinfo['pitch']
        # 真链比例反推链环尺寸：p = Lo − 1.5t、Lo = 1.28Wo、t = 0.31Wo ⇒ Wo = p / 0.815
        Wo = p / (a.length_ratio - 1.5 * a.wire_ratio)
        t = max(Wo * a.wire_ratio, 1.0)
        frames = _frames_from_nodes(nodes, Wo, t, a.tilt, length_ratio=a.length_ratio)
        hang_note = ('；悬挂解：节距 %.1f px、链环外宽 %.1f px、垂度 %.1f px、段长误差 %.2e'
                     % (p, Wo, hinfo['sag'], max(abs(hinfo['seg_min'] - p), abs(hinfo['seg_max'] - p))))
        if a.load > 0:
            hang_note += '、载荷 %.1f 节重（第 %d 号节点）' % (a.load, hinfo['load_node'])
        kw['frames'] = frames
        paths = []
    if a.compare:
        import time
        t0 = time.perf_counter()
        img3, al3, sh3, i3 = render_chain(base.shape[:2], paths, occ_px=a.occ_px, **kw)
        t3 = time.perf_counter() - t0
        t0 = time.perf_counter()
        imgf, alf, shf, inf = render_chain_fast(base.shape[:2], paths, contact_px=2.0, **kw)
        tf = time.perf_counter() - t0
        d = np.abs(img3 - imgf)[al3 > 0.5].mean() if (al3 > 0.5).any() else 0.0
        big = float(((np.abs(img3 - imgf).max(axis=2) > 24) & (al3 > 0.5)).mean() * 100)
        print('3D %.0f ms / fast %.0f ms（%.1f×）  链内像素平均差 %.2f，差>24 的像素占 %.2f%%'
              % (t3 * 1000, tf * 1000, t3 / max(tf, 1e-9), d, big))
        img, alpha, sh, info = imgf, alf, shf, inf
    elif a.fast:
        img, alpha, sh, info = render_chain_fast(base.shape[:2], paths, contact_px=2.0, **kw)
    else:
        img, alpha, sh, info = render_chain(base.shape[:2], paths, occ_px=a.occ_px, **kw)
    save_all(a.out_dir, base, img, alpha, sh)
    msg = '链条：%d 段走向、%d 个链节 → 覆盖 %.2f%%' % (
        len(paths) if frames is None else len(frames), info['links'],
        float((alpha > 0.5).mean()) * 100)
    if 'lk_median' in info:
        msg += '；相邻环链接数中位 %.2f（扣上 %d/%d 对）' % (
            info['lk_median'], info['lk_linked'], info['lk_pairs'])
    print(msg + hang_note + '  输出 %s/chain_composite.png' % a.out_dir)
    return 0


if __name__ == '__main__':
    sys.exit(main())
