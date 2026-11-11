#!/usr/bin/env python3
"""绳子：从"人画的走向"里提取中心线＋粗细，再程序化画出绞绳纹理（给重绘模型当先验）。

为什么值得程序化：绳子不涉及人体/布料那种复杂几何，它的样子就是**一条沿走向的螺旋股纹**：
  ① 走向（中心线）与粗细可以从人涂的区域里量出来；
  ② 股纹是中心线的函数（螺旋相位 = 弧长/节距 + 周向角），逐像素可算；
  ③ 于是"人画走势 → 抽出区域 → 画纹理"这条链路不需要模型，几十毫秒出图，
     而且结果可以直接当 SetLatentNoiseMask 的先验（比让模型从一条平色带里猜股纹稳得多）。

三个子命令：
    path   SRC  --out-dir D            从图/图层里提取走向（SRC 可以是 human_canvas 的图层）
    render BASE --path D/rope_path.json --out-dir D2  沿走向画绞绳并合成
    auto   BASE --stroke SRC --out-dir D              一步到位（path + render）

SRC 的取用方式 `--source`：
    alpha  human_canvas 导出的图层（alpha=画过的地方）——**默认**
    gray   白底黑/黑的蒙版图（灰度 > --thr 算绳）
    red    HSV 取正红（复用 red_mask.py 的判据，用来从成品图里抠出已有的红绳）
    dark   亮度 < --thr（人用黑笔画的线）

例：
    python rope_texture.py auto upload/midautumn_5000_3000x1830.png \\
        --stroke canvas_rope2/layer_L1.png --out-dir out_rope --strands 3 --pitch 3.0
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

import cv2
import numpy as np

# ---------------------------------------------------------------- 取区域


def mask_from_source(src_path: str, source: str, thr: int = 127, hue_max: float = 16.0,
                     sat_min: float = 0.55, val_min: float = 0.30) -> np.ndarray:
    """把 SRC 变成 bool 蒙版：True = 绳子（人涂过的地方）。"""
    im = cv2.imread(src_path, cv2.IMREAD_UNCHANGED)
    if im is None:
        raise SystemExit('读不到图：%s' % src_path)
    if source == 'alpha':
        if im.ndim != 3 or im.shape[2] != 4:
            raise SystemExit('--source alpha 需要 RGBA 图层（human_canvas 导出的 layer_L*.png）')
        return im[:, :, 3] > thr
    if im.ndim == 3 and im.shape[2] == 4:
        im = im[:, :, :3]
    if source == 'gray':
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) if im.ndim == 3 else im
        return g > thr
    if source == 'dark':
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) if im.ndim == 3 else im
        return g < thr
    if source == 'red':
        hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
        h, s, v = hsv[:, :, 0].astype(np.float32) * 2.0, hsv[:, :, 1] / 255.0, hsv[:, :, 2] / 255.0
        return ((h <= hue_max) | (h >= 360.0 - hue_max)) & (s >= sat_min) & (v >= val_min)
    raise SystemExit('未知 --source %s' % source)


def clean_mask(m: np.ndarray, min_area: int, close: int) -> np.ndarray:
    u = (m.astype(np.uint8)) * 255
    if close:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (close, close))
        u = cv2.morphologyEx(u, cv2.MORPH_CLOSE, k)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(u, 8)
    keep = np.zeros_like(u)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= min_area:
            keep[lab == i] = 255
    return keep > 0


# ---------------------------------------------------------------- 走向提取


def _neighbours(y, x, h, w):
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w:
                yield ny, nx


def prune_skeleton(skel: np.ndarray, iters: int = 8) -> np.ndarray:
    """剪掉长度 ≤ iters 的毛刺。手涂笔画经细化后到处是 2–6 px 的小分叉，
    不剪的话走线会在第一个死胡同就停住（实测真实件因此碎成 999+4 段）。"""
    s = skel.copy()
    for _ in range(max(0, iters)):
        nb = cv2.filter2D(s.astype(np.uint8), -1, np.ones((3, 3), np.uint8),
                          borderType=cv2.BORDER_CONSTANT) - s.astype(np.uint8)
        ends = (s > 0) & (nb <= 1)
        if not ends.any():
            break
        s[ends] = False
    return s


def trace_paths(skel: np.ndarray, min_len: int = 30):
    """把 1px 骨架走成有序折线。**交叉口走最直的那条**——绳子自己压自己时不该拐弯。

    返回 [[(y,x), ...], ...]，按长度降序；未走到的零碎骨架作为额外路径给出。
    """
    h, w = skel.shape
    pts = set(zip(*np.nonzero(skel)))
    deg = {}
    for (y, x) in pts:
        deg[(y, x)] = sum(1 for n in _neighbours(y, x, h, w) if n in pts)

    def walk(start, unvisited):
        path = [start]
        unvisited.discard(start)
        cur, prev = start, None
        while True:
            nbrs = [n for n in _neighbours(*cur, h, w) if n in unvisited]
            if not nbrs:
                # 允许"跳一格"接上被交叉口切断的下一段（8 邻域断裂的常见情形）
                nbrs = [n for n in _neighbours(*cur, h, w) if n in pts and n not in path[-3:]]
                nbrs = [n for n in nbrs if n in unvisited]
                if not nbrs:
                    break
            if len(nbrs) > 1:
                # 方向延续：取与"最近 6 个点的平均方向"最一致的那个
                k = min(6, len(path))
                dy = cur[0] - path[-k][0]
                dx = cur[1] - path[-k][1]
                nrm = math.hypot(dy, dx) or 1.0
                dy, dx = dy / nrm, dx / nrm
                nbrs.sort(key=lambda n: -(dy * (n[0] - cur[0]) + dx * (n[1] - cur[1])))
            nxt = nbrs[0]
            path.append(nxt)
            unvisited.discard(nxt)
            prev, cur = cur, nxt
        return path

    unvisited = set(pts)
    paths = []
    # 先从端点（度=1）走：绳子两头是端点，走出来的顺序最自然
    ends = sorted([p for p in pts if deg[p] == 1])
    for e in ends:
        if e in unvisited:
            paths.append(walk(e, unvisited))
    while unvisited:                       # 闭合环 / 全是交叉口的碎段
        seed = max(unvisited, key=lambda p: deg[p])
        paths.append(walk(seed, unvisited))
    paths = [p for p in paths if len(p) >= min_len]
    paths.sort(key=len, reverse=True)
    return paths


def resample(path, r_of_point, spacing=1.0):
    """按弧长重采样，返回 (pts[N,2](y,x), s[N], r[N], tangent[N,2])。"""
    P = np.asarray(path, dtype=np.float64)
    d = np.linalg.norm(np.diff(P, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(d)])
    r = np.asarray(r_of_point, dtype=np.float64)
    n = max(2, int(s[-1] / spacing) + 1)
    si = np.linspace(0, s[-1], n)
    yy = np.interp(si, s, P[:, 0])
    xx = np.interp(si, s, P[:, 1])
    rr = np.interp(si, s, r)
    # 中心差分切线
    ty = np.gradient(yy)
    tx = np.gradient(xx)
    nrm = np.hypot(ty, tx)
    nrm[nrm == 0] = 1.0
    return np.stack([yy, xx], axis=1), si, rr, np.stack([ty / nrm, tx / nrm], axis=1)


def join_fragments(paths, gap: float = 6.0):
    """把端点彼此接近的碎片接起来（毛刺剪枝后仍可能断开 1–3 px）。
    贪心：每轮找"一对端点距离最小且方向不打架"的两段，接上；直到没有可接的。"""
    paths = [list(p) for p in paths]
    while True:
        best = None
        for a in range(len(paths)):
            for b in range(a + 1, len(paths)):
                for ea, pa in ((0, paths[a][0]), (len(paths[a]) - 1, paths[a][-1])):
                    for eb, pb in ((0, paths[b][0]), (len(paths[b]) - 1, paths[b][-1])):
                        d = math.hypot(pa[0] - pb[0], pa[1] - pb[1])
                        if d <= gap and (best is None or d < best[0]):
                            best = (d, a, b, ea, eb)
        if best is None:
            break
        _d, a, b, ea, eb = best
        A = list(paths[a])
        B = list(paths[b])
        if ea == 0:
            A = A[::-1]
        if eb == len(B) - 1:
            B = B[::-1]
        merged = A + B
        paths = [p for i, p in enumerate(paths) if i not in (a, b)] + [merged]
    paths.sort(key=len, reverse=True)
    return paths


def skeletonize_mask(mask: np.ndarray) -> np.ndarray:
    """骨架化：**优先 skimage**（保证 1 px）。

    实测（2026-09-26）：`cv2.ximgproc.thinning` 在这类抗锯齿蒙版上会给出 **2 px 宽**的"骨架"
    —— 891 个骨架像素里 529 个的 8 邻域度数 ≥3，于是"度≠2 就是节点"的判据会把一条干净曲线
    判出几百个节点（条状区被挖空）。skimage 的 skeletonize 没有这个问题。
    """
    try:
        from skimage.morphology import skeletonize as sk_skel
        return sk_skel(mask)
    except Exception:
        return cv2.ximgproc.thinning((mask.astype(np.uint8)) * 255,
                                     thinningType=cv2.ximgproc.THINNING_ZHANGSUEN) > 127


def drop_blob_components(mask: np.ndarray, min_ratio: float = 4.0):
    """丢掉"团块"成分，只留条状的。返回 (新蒙版, 被丢掉的 [(面积, 比值, x, y)])。

    判据：`面积 / (π · 最大内切半径²)` —— 条状成分远大于 1（实测绳带 4.6–55），
    团块接近 1（实测红桌布 1.6、红垫子 3.4）。**只按形状**，不看颜色，
    所以"暗红的绳子"不会被误伤。
    """
    n, lab, st, _ = cv2.connectedComponentsWithStats((mask.astype(np.uint8)), 8)
    keep = np.zeros(mask.shape, bool)
    dropped = []
    for i in range(1, n):
        comp = lab == i
        dt = cv2.distanceTransform(comp.astype(np.uint8), cv2.DIST_L2, 5)
        rmax = float(dt.max())
        ratio = float(comp.sum()) / (np.pi * max(rmax, 1e-6) ** 2)
        if ratio >= min_ratio:
            keep |= comp
        else:
            dropped.append((int(st[i, cv2.CC_STAT_AREA]), ratio,
                            int(st[i, cv2.CC_STAT_LEFT]), int(st[i, cv2.CC_STAT_TOP])))
    return keep, dropped


def extract_path(mask: np.ndarray, smooth: int = 9, min_len: int = 30, spacing: float = 1.0,
                 prune: int = 8, join_gap: float = 6.0):
    """蒙版 → 走向。返回 dict（含 paths 列表：点/s/半径/切线）。"""
    u8 = (mask.astype(np.uint8)) * 255
    dist = cv2.distanceTransform(u8, cv2.DIST_L2, 5)          # 到边缘的距离 → 半径
    skel = skeletonize_mask(mask)
    skel = prune_skeleton(skel, prune)
    raw = trace_paths(skel, min_len=min_len)
    before = len(raw)
    raw = join_fragments(raw, gap=join_gap)
    print('  骨架 %d px → 走线 %d 段（拼接后 %d 段）' % (skel.sum(), before, len(raw)))

    out = []
    for p in raw:
        rr = np.array([dist[y, x] for (y, x) in p], dtype=np.float64)
        if smooth > 1:
            rr = cv2.GaussianBlur(rr.reshape(-1, 1).astype(np.float32), (1, smooth), 0).ravel()
        pts, s, r, tg = resample(p, rr, spacing=spacing)
        out.append({
            'n': int(len(s)),
            'length': float(s[-1]),
            'radius_mean': float(r.mean()),
            'radius_min': float(r.min()),
            'radius_max': float(r.max()),
            'points': pts.tolist(),          # (y, x)
            's': s.tolist(),
            'radius': r.tolist(),
            'tangent': tg.tolist(),
        })
    return {'skeleton_px': int(skel.sum()), 'paths': out}


# ---------------------------------------------------------------- 纹理渲染


def _cum_phase(s, r, pitch_factor):
    """螺旋相位 φ(s)=∫ds/(k·直径)，让股纹密度跟着绳子粗细走（粗绳节距也大）。"""
    pitch = np.maximum(pitch_factor * 2.0 * r, 1e-3)
    dphi = np.diff(s) / pitch[:-1]
    return np.concatenate([[0.0], np.cumsum(dphi)])


# 光照方向预设：**从绳子指向光源**，屏幕坐标 y 向下 ⇒ 'ul' = 光从左上打过来
LIGHT_PRESETS = {'ul': (-0.7, -0.7), 'u': (0.0, -1.0), 'ur': (0.7, -0.7), 'r': (1.0, 0.0),
                 'dr': (0.7, 0.7), 'd': (0.0, 1.0), 'dl': (-0.7, 0.7), 'l': (-1.0, 0.0)}


def parse_light_dir(txt):
    """'ul' 之类的预设名，或 'lx,ly' 数值。

    数值形态必须写成 `--light-dir=-0.7,-0.7`：argparse 只把**纯数字**当负数，
    `-0.7,-0.7` 会被当成选项名 —— 所以预设名是给手打用的短路径。
    """
    t = str(txt).strip().lower()
    if t in LIGHT_PRESETS:
        return LIGHT_PRESETS[t]
    parts = t.replace(' ', '').split(',')
    if len(parts) == 2:
        try:
            return (float(parts[0]), float(parts[1]))
        except ValueError:
            pass
    raise SystemExit('--light-dir 要写预设名（ul/u/ur/r/dr/d/dl/l）或 lx,ly'
                     '（数值用 = 传：--light-dir=-0.7,-0.7）')


def _light_terms(tg, idx, light_dir, light_front):
    """把"屏幕上的全局光方向"投影到每根绳的**局部横截面**上。

    返回 (gl, lz)：
      gl —— 光照在横截面法线上的分量，决定**亮面在绳的哪一侧**以及高光带的位置；
      lz —— 朝观众的那一份（不随绳子走向变），保证正对镜头的绳子不会整条全黑。

    `light_dir` 是**从绳子指向光源**的方向 (lx, ly)，屏幕坐标、y 向下 ⇒ 左上来光 = (-1,-1)。
    横截面上 u>0 那一侧在屏幕上的方向是切线逆时针转 90°：(-ty, tx)。
    """
    lx, ly = float(light_dir[0]), float(light_dir[1])
    nrm = math.hypot(lx, ly)
    if nrm < 1e-9:
        lx, ly, nrm = 0.0, -1.0, 1.0
    lx, ly = lx / nrm, ly / nrm
    front = float(min(max(light_front, 0.0), 0.95))
    ty, tx = tg[idx, 0], tg[idx, 1]
    tn = np.hypot(ty, tx)
    tn = np.where(tn < 1e-9, 1.0, tn)
    gl = (tx * ly - ty * lx) / tn * math.sqrt(1.0 - front * front)
    return gl, front


def render_rope(shape, path, strands=3, pitch_factor=3.0, width_scale=1.0,
                color_hi=(0x2f, 0x34, 0xe0), color_lo=(0x12, 0x0d, 0x7a),   # BGR：高光/暗部
                light=-0.35, ripple=0.012, feather=1.2, shadow=0, seed=0, relief=1.0,
                soft_shade=True, prof_pow=0.45, crease_pow=2.6, hl_strand=0.18,
                light_dir=None, light_front=0.5):
    """沿走向画绞绳。返回 (bgr 图, alpha, 接触阴影)。这里全是向量化 numpy，2000×1220 约 0.2 s。

    `light_dir=(lx,ly)` 给了就启用**全局光照**：绳子按这个屏幕方向分成向光面/背光面，
    和绳子的走向无关（同一根绳绕一圈，亮面始终在世界坐标的同一侧）；不给就退回旧的
    `light` 标量（高光带固定在横截面坐标 light 处，随走向旋转 —— 只适合单根直绳）。
    """
    h, w = shape
    pts = np.asarray(path['points'], dtype=np.float64)      # (N,2) y,x
    s = np.asarray(path['s'], dtype=np.float64)
    r = np.asarray(path['radius'], dtype=np.float64) * width_scale
    tg = np.asarray(path['tangent'], dtype=np.float64)
    phi = _cum_phase(s, r, pitch_factor)

    # 1) 中心线像素图（只为快速粗筛用），精确归属用 KD-tree 查最近点
    center = np.zeros((h, w), np.uint8)
    py = np.clip(np.round(pts[:, 0]).astype(np.int32), 0, h - 1)
    px = np.clip(np.round(pts[:, 1]).astype(np.int32), 0, w - 1)
    center[py, px] = 255
    dist = cv2.distanceTransform(255 - center, cv2.DIST_L2, 5)

    # 2) 只在"可能属于绳子"的像素上做最近点查询（比全图快几十倍）
    maxr = float(r.max())
    cand = dist <= maxr * 1.4 + max(feather, 0.5)
    ys, xs = np.nonzero(cand)
    if len(ys) == 0:
        return np.zeros((h, w, 3), np.float32), np.zeros((h, w), np.float32), None
    from scipy.spatial import cKDTree
    tree = cKDTree(pts[:, ::-1])                     # (x, y)
    d, i = tree.query(np.stack([xs, ys], axis=1), k=1, workers=-1)
    d = d.astype(np.float64)
    ri = r[i]
    keep = d <= ri * 1.05                            # 半径内的才算绳子
    ys, xs, i, d, ri = ys[keep], xs[keep], i[keep], d[keep], ri[keep]
    if len(ys) == 0:
        return np.zeros((h, w, 3), np.float32), np.zeros((h, w), np.float32), None

    # 3) 有符号横向偏移 u（用切线与"像素−中心"的叉积定符号）
    cy, cx = pts[i, 0], pts[i, 1]
    ty, tx = tg[i, 0], tg[i, 1]
    cross = tx * (ys - cy) - ty * (xs - cx)
    u = np.where(cross >= 0, d, -d)
    q = np.clip(u / np.maximum(ri, 1e-3), -1.0, 1.0)          # 归一化横向坐标

    # 4) 相位：弧长相位 + 周向角（= 表面绕一圈）
    theta = np.arcsin(q)
    phase = phi[i] + theta / (2.0 * math.pi)

    # 5) 股纹：每股中间亮、股与股交界处是暗缝
    #    三个指数决定"像绳"还是"像一串珠子"（2026-09-26 用户实测反馈）：
    #      prof_pow  小 → 股身中央平台宽（绳子是圆的，不是尖的）
    #      crease_pow 大 → 股缝**细**（原来 1.6 太宽，每个交叉处糊成一条横带 → 一截一截）
    #      hl_strand 小 → 沿长度那条高光**连续**（否则每股自己一坨亮 → 珠子）
    f = np.mod(phase * strands, 1.0)
    prof = np.sin(math.pi * f) ** prof_pow                   # 股中央 1 → 交界 0
    crease = np.clip(1.0 - np.sin(math.pi * f), 0, 1) ** crease_pow

    # 6) 圆柱明暗：光从左上来（light<0 表示偏向 u<0 的一侧）
    #    relief = "突出程度"：放大股缝、股身高光与轮廓起伏，小值就变得平缓
    prof_r = np.clip(prof * relief, 0, 1)
    surf = np.sqrt(np.clip(1.0 - q * q, 0, 1))
    if light_dir is None:
        cross_shade = 0.38 + 0.62 * surf
        hl = np.exp(-(((q - light) / 0.30) ** 2))            # 圆柱上的高光带
    else:
        # 冯氏式：N·L = q·gl + surf·lz；亮面/暗面由此在世界坐标上固定下来。
        gl, lz = _light_terms(tg, i, light_dir, light_front)
        ndl = np.clip(q * gl + surf * lz, -1.0, 1.0)
        cross_shade = 0.34 + 0.66 * np.clip(ndl, 0, 1) - 0.30 * np.clip(-ndl, 0, 1)
        q_h = gl / np.sqrt(gl * gl + lz * lz + 1e-12)        # N·L 取最大处 = 高光带中心
        hl = np.exp(-(((q - q_h) / 0.30) ** 2))
    lum = (cross_shade * (0.50 + 0.50 * prof_r)
           + hl * (0.36 + hl_strand * prof_r))
    lum = lum * (1.0 - 0.48 * relief * crease) - 0.26 * relief * crease
    if soft_shade:
        # **软压缩**：直接 clip 会把高光侧整片裁成同一个亮红，细绳上等于把股纹抹掉
        # （实测：18 px 宽的绳子在默认参数下看着就是一条平色带）。tanh 压缩保住了亮部里的层次。
        lum = np.tanh(1.15 * lum) / math.tanh(1.15)
    lum = np.clip(lum, 0.0, 1.4)

    # 7) 半径随螺旋**极轻微**起伏。
    #    ⚠ 这里曾经默认 0.05，结果绳子被"收腰"成一节一节的莲藕：真实绳子的外径几乎是常数，
    #    拧的痕迹在**表面**（外面的股盖住芯），不在轮廓上。所以默认降到 0.012，
    #    想做出"粗缆那种明显的鼓包"再把 轮廓起伏 往右拉。
    r_wob = ri * (1.0 + ripple * relief * np.cos(2.0 * math.pi * phase))
    alpha = np.clip((r_wob - d) / max(feather, 0.5) + 0.5, 0.0, 1.0)

    lo = np.asarray(color_lo, dtype=np.float32)
    hi = np.asarray(color_hi, dtype=np.float32)
    t = np.clip(lum, 0, 1)[:, None]
    col = lo[None, :] * (1 - t) + hi[None, :] * t
    # 边缘压暗（环境光遮蔽），让绳子从底图里"鼓"出来
    col *= (0.72 + 0.28 * surf)[:, None]

    img = np.zeros((h, w, 3), np.float32)
    a = np.zeros((h, w), np.float32)
    img[ys, xs] = col
    a[ys, xs] = alpha
    if shadow:
        k = int(max(1, shadow)) | 1
        blur = cv2.GaussianBlur(a, (k * 2 + 1, k * 2 + 1), 0)
        if light_dir is None:
            oy = ox = max(1, shadow // 2)                    # 旧行为：光在左上
        else:
            lx, ly = float(light_dir[0]), float(light_dir[1])
            nrm = math.hypot(lx, ly) or 1.0
            # 影子落在**背离光源**的一侧（np.roll 的正方向 = y 向下 / x 向右）
            oy = int(round(-ly / nrm * max(1.0, shadow / 2.0)))
            ox = int(round(-lx / nrm * max(1.0, shadow / 2.0)))
        sh = np.roll(np.roll(blur, oy, axis=0), ox, axis=1)
        return img, a, np.clip(sh - a, 0, 1)      # 影子只在合成时压暗底图，不参与绳子本身
    return img, a, None


# ---------------------------------------------------------------- 输出


def save_all(out_dir, base_bgr, img_f, alpha, shadow_a=None, tag='rope'):
    os.makedirs(out_dir, exist_ok=True)
    h, w = alpha.shape
    a8 = np.clip(alpha * 255, 0, 255).astype(np.uint8)
    col8 = np.clip(img_f, 0, 255).astype(np.uint8)
    layer = np.dstack([col8, a8])
    cv2.imwrite(os.path.join(out_dir, tag + '_layer.png'), layer)
    cv2.imwrite(os.path.join(out_dir, tag + '_mask.png'), a8)
    # LoadImage 的 MASK = 1 - alpha（坑 24）：要让 MASK 选中绳子，alpha 必须放"反相"
    inv = np.dstack([np.full((h, w), 255, np.uint8)] * 3 + [(255 - a8)])
    cv2.imwrite(os.path.join(out_dir, tag + '_for_loadimage.png'), inv)

    base = base_bgr.astype(np.float32)
    if shadow_a is not None:
        base = base * (1.0 - 0.55 * shadow_a[..., None])
    comp = base * (1 - alpha[..., None]) + img_f * alpha[..., None]
    comp8 = np.clip(comp, 0, 255).astype(np.uint8)
    cv2.imwrite(os.path.join(out_dir, tag + '_composite.png'), comp8)

    strip = np.concatenate([base_bgr, comp8], axis=1)
    cv2.imwrite(os.path.join(out_dir, tag + '_ab.png'), strip)
    return comp8


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)

    p1 = sub.add_parser('path', help='从图/图层里提取走向')
    p1.add_argument('src')
    p1.add_argument('--out-dir', required=True)
    p1.add_argument('--source', default='alpha', choices=('alpha', 'gray', 'red', 'dark'))
    p1.add_argument('--thr', type=int, default=127)
    p1.add_argument('--min-area', type=int, default=200)
    p1.add_argument('--close', type=int, default=5)
    p1.add_argument('--smooth', type=int, default=9)
    p1.add_argument('--min-len', type=int, default=30)
    p1.add_argument('--spacing', type=float, default=1.0)
    p1.add_argument('--drop-blobs', type=float, nargs='?', const=4.0, default=0.0,
                    metavar='RATIO',
                    help='丢掉团块成分（默认关）。**从成品图里抽绳**时要开：画面里的红印章、'
                         '红桌布、红垫子也是红的，但形状是团块。判据 面积/(π·最大内切半径²)：'
                         '实测绳带 4.6–55、团块 1.6–3.4，所以默认 RATIO=4。'
                         '人画的引导线不要开 —— 打结/堆积处本来就是团块')
    p1.add_argument('--region', default='',
                    help='只看这一块 x0,y0,x1,y1（从成品图抽绳时强烈建议给）：'
                         '画面里"细长又发红"的非绳元素（猫嘴的暗红线、木纹）形状上和绳子没法分，'
                         '只能靠人圈定范围');

    for nm, helptext in (('render', '沿已有走向画绳子'), ('auto', '一步到位')):
        p = sub.add_parser(nm, help=helptext)
        p.add_argument('base')
        p.add_argument('--out-dir', required=True)
        if nm == 'render':
            p.add_argument('--path', required=True)
        else:
            p.add_argument('--stroke', required=True)
            p.add_argument('--source', default='alpha', choices=('alpha', 'gray', 'red', 'dark'))
            p.add_argument('--min-area', type=int, default=200)
            p.add_argument('--smooth', type=int, default=9)
        p.add_argument('--strands', type=int, default=3)
        p.add_argument('--pitch', type=float, default=3.0, help='节距 = pitch × 直径')
        p.add_argument('--width-scale', type=float, default=1.0)
        p.add_argument('--color-hi', default='2a23d8', help='高光色（RRGGBB）')
        p.add_argument('--color-lo', default='100a6d', help='暗部色（RRGGBB）')
        p.add_argument('--light', type=float, default=-0.35)
        p.add_argument('--light-dir', default='',
                       help='全局光照方向：预设 ul/u/ur/r/dr/d/dl/l，或 lx,ly'
                            '（**从绳子指向光源**，屏幕坐标 y 向下；数值要写成 --light-dir=-0.7,-0.7）。'
                            '给了就按世界方向分明暗面，不再用 --light')
        p.add_argument('--light-front', type=float, default=0.5,
                       help='前方光比例 0..0.95：光有多少来自观众这一侧（太小则顺着光走的绳会全黑）')
        p.add_argument('--ripple', type=float, default=0.05)
        p.add_argument('--relief', type=float, default=1.0, help='突出程度：股缝/高光/轮廓起伏的放大倍数')
        p.add_argument('--feather', type=float, default=1.2)
        p.add_argument('--shadow', type=int, default=0)
        p.add_argument('--path-index', type=int, default=0, help='多条走向时用第几条')
        p.add_argument('--all-paths', action='store_true', help='画出全部走向（手涂常是多段）')
        p.add_argument('--max-paths', type=int, default=12)
        p.add_argument('--fill', default='', help='交叉/打结区域用平色补上（给 rope_segments 的输出目录），'
                                                  '避免先验上留下空洞；这些区域仍会被单独标成 mask 另行处理')
        p.add_argument('--width', type=float, default=0.0,
                       help='绝对宽度（px，整根）。人的笔画常比最终绳细，用它覆盖量出来的粗细')
        p.add_argument('--scale', type=float, default=1.0, help='把走向整体缩放（图层与底图不同尺寸时用）')

    a = ap.parse_args()

    def hex2bgr(x):
        v = int(x, 16)
        return (v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF)   # 输入 RRGGBB → BGR

    if a.cmd == 'path':
        m = clean_mask(mask_from_source(a.src, a.source, a.thr), a.min_area, a.close)
        if a.region:
            x0, y0, x1, y1 = [int(v) for v in a.region.replace(' ', '').split(',')]
            box = np.zeros(m.shape, bool)
            box[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = True
            print('  只在 (%d,%d)-(%d,%d) 里找：蒙版 %.2f%% → %.2f%%'
                  % (x0, y0, x1, y1, 100 * m.mean(), 100 * (m & box).mean()))
            m = m & box
        dropped = []
        if a.drop_blobs > 0:
            m, dropped = drop_blob_components(m, a.drop_blobs)
            for area, ratio, bx, by in dropped:
                print('  丢掉团块：面积 %6d px，左上 (%d,%d)，形状比 %.1f < %.1f'
                      % (area, bx, by, ratio, a.drop_blobs))
            print('  只留条状成分：%.2f%% 的画面' % (100 * m.mean()))
        info = extract_path(m, smooth=a.smooth, min_len=a.min_len, spacing=a.spacing)
        os.makedirs(a.out_dir, exist_ok=True)
        json.dump(info, open(os.path.join(a.out_dir, 'rope_path.json'), 'w', encoding='utf-8'), indent=1)
        cv2.imwrite(os.path.join(a.out_dir, 'rope_mask.png'),
                    (m.astype(np.uint8) * 255))
        vis = np.zeros(m.shape, np.uint8)
        for k, p in enumerate(info['paths']):
            pts = np.asarray(p['points'])[:, ::-1].astype(np.int32)   # y,x → x,y
            cv2.polylines(vis, [pts.reshape(-1, 1, 2)], False, 255, 1)
            cv2.circle(vis, tuple(pts[0]), 4, 200, -1)
            cv2.circle(vis, tuple(pts[-1]), 4, 128, -1)
            print('走向#%d: %d 点  长 %.0f px  半径 %.1f–%.1f (均值 %.1f)'
                  % (k, p['n'], p['length'], p['radius_min'], p['radius_max'], p['radius_mean']))
        cv2.imwrite(os.path.join(a.out_dir, 'rope_centerline.png'), vis)
        print('骨架 %d px，写出 %d 条走向%s → %s/rope_path.json'
              % (info['skeleton_px'], len(info['paths']),
                 '（丢掉 %d 个团块）' % len(dropped) if dropped else '', a.out_dir))
        return 0

    base = cv2.imread(a.base, cv2.IMREAD_COLOR)
    if base is None:
        raise SystemExit('读不到底图：%s' % a.base)
    h, w = base.shape[:2]

    if a.cmd == 'auto':
        m = clean_mask(mask_from_source(a.stroke, a.source), a.min_area, 5)
        if (m.shape[1], m.shape[0]) != (w, h):
            m = cv2.resize(m.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST) > 0
        info = extract_path(m, smooth=a.smooth, min_len=20)
        os.makedirs(a.out_dir, exist_ok=True)
        json.dump(info, open(os.path.join(a.out_dir, 'rope_path.json'), 'w', encoding='utf-8'), indent=1)
    else:
        info = json.load(open(a.path, encoding='utf-8'))

    if not info['paths']:
        raise SystemExit('没提取到走向：检查 --source/--thr，或人的笔画太短')

    def prep(p):
        p = dict(p)
        pts = np.asarray(p['points'], dtype=np.float64)
        rr = np.asarray(p['radius'], dtype=np.float64)
        if a.scale != 1.0:
            pts, rr = pts * a.scale, rr * a.scale
        if a.width > 0:
            rr = np.full_like(rr, a.width / 2.0)
        elif a.width_scale != 1.0:
            rr = rr * a.width_scale
        p['points'], p['radius'] = pts.tolist(), rr.tolist()
        p['s'] = (np.asarray(p['s']) * a.scale).tolist()
        # 半径改了要重算切线方向上的采样（点没变，切线仍有效）
        return p

    todo = info['paths'][:a.max_paths] if a.all_paths else \
        [info['paths'][min(a.path_index, len(info['paths']) - 1)]]
    print('画 %d 条走向（共 %d 条）%s'
          % (len(todo), len(info['paths']),
             '，宽度覆盖为 %.1f px' % a.width if a.width > 0 else ''))

    img = np.zeros((h, w, 3), np.float32)
    alpha = np.zeros((h, w), np.float32)
    shadow_a = None
    ldir = None
    if a.light_dir:
        ldir = parse_light_dir(a.light_dir)
        print('全局光照方向 (%.2f, %.2f)（从绳子指向光源，y 向下），前方光 %.2f'
              % (ldir[0], ldir[1], a.light_front))
    for k, p in enumerate(todo):
        p = prep(p)
        im1, al1, sh1 = render_rope(
            (h, w), p, strands=a.strands, pitch_factor=a.pitch, width_scale=1.0,
            color_hi=hex2bgr(a.color_hi), color_lo=hex2bgr(a.color_lo),
            light=a.light, ripple=a.ripple, feather=a.feather, shadow=a.shadow, relief=a.relief,
            light_dir=ldir, light_front=a.light_front)
        new = al1 > alpha
        img[new] = im1[new]
        alpha = np.maximum(alpha, al1)
        if sh1 is not None:
            shadow_a = sh1 if shadow_a is None else np.maximum(shadow_a, sh1)

    # 交叉/打结区：条状段到那里就停了（谁压谁、怎么绕要特殊处理）——
    # 但给先验留个空洞不好用，所以用平色补上，并把区域标进 mask 让后续步骤处理。
    if a.fill:
        jm = cv2.imread(os.path.join(a.fill, 'junction_mask.png'), cv2.IMREAD_GRAYSCALE)
        km = cv2.imread(os.path.join(a.fill, 'knot_mask.png'), cv2.IMREAD_GRAYSCALE)
        region = np.zeros((h, w), bool)
        if jm is not None:
            region |= jm > 0
        if km is not None:
            region |= km > 0
        if region.any():
            m = (region.astype(np.uint8) * 255)
            soft = cv2.GaussianBlur(m, (5, 5), 0).astype(np.float32) / 255.0
            flat = np.asarray(hex2bgr(a.color_lo), np.float32) * 1.25
            put = soft > alpha
            img[put] = flat[None, :]
            alpha = np.maximum(alpha, soft)
            cv2.imwrite(os.path.join(a.out_dir, 'junction_fill_mask.png'), m)
            print('  交叉/打结区平色补上 %.3f%%（这些像素仍属"待特殊处理"，已写出 junction_fill_mask.png）'
                  % (100 * region.mean()))

    comp = save_all(a.out_dir, base, img, alpha, shadow_a)
    print('绳子覆盖 %.2f%%  → %s/rope_layer.png（+ mask / for_loadimage / composite / ab）'
          % (100 * (alpha > 0.5).mean(), a.out_dir))
    return 0


if __name__ == '__main__':
    sys.exit(main())
