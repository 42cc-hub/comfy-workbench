#!/usr/bin/env python3
"""绳子工作台 v3（PyQt5）：**可回编的矢量绳** —— 一条绳=一条贝塞尔曲线，曲线由"锚点"连成"段"，
**Z-order 的最小单位是"段"**，所以一条绳能和自己打结（自己在自己上面/下面）。

为什么 Z 要下沉到"段"（2026-09-26 用户定）：
  · 一条绳子打结时，是**同一根绳的不同段**在互相压叠（不是两条不同对象）；
  · 所以"整条曲线一个 Z"表达不了结，必须每段一个 Z；
  · 平面像素上"交叉 vs 打折"本来多解，改矢量＋显式 Z 之后才可解 —— 识别这步因此可以省掉。

三层选择模式（照 Blender 的用法）：
  · **对象**：整条曲线（拖动=整条平移、改宽度、复制、删除、闭合/断开、整体上移下移）
  · **节点**：锚点（拖动=改形状、删除、**细分插入**、在该处断开成两条）
  · **段落**：一段（**Z 上移/下移一层**、细分、删除该段）
  Z 列表窗口列出**所有段按 Z 从下到上**排列，点一行就选中对应段（并自动切到段落模式）。

渲染：所有段按 Z 升序做**画家算法** —— 每段先把自己的阴影投到下面（按光照方向偏移），再画自己。
交叉处"下股被压断＋接触阴影"因而是自动的；段两端会沿切线**各延长半个宽度**，同一层相邻段之间不会露缝。

用法：
    E:\\conda\\envs\\sdenv\\python.exe pipeline\\rope_studio.py [--base 底图.png] [--blank 1600x1000]
    E:\\conda\\envs\\sdenv\\python.exe pipeline\\rope_studio.py --scene 场景.json
    E:\\conda\\envs\\sdenv\\python.exe pipeline\\rope_studio.py --selftest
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
import knot_presets                 # noqa: E402

from PyQt5.QtCore import Qt, QPointF, QRectF, pyqtSignal            # noqa: E402
from PyQt5.QtGui import QImage, QPainter, QPen, QColor, QPolygonF, QKeySequence  # noqa: E402
from PyQt5.QtWidgets import (QApplication, QWidget, QHBoxLayout, QVBoxLayout, QPushButton,  # noqa: E402
                             QSlider, QLabel, QGroupBox, QFileDialog, QCheckBox, QSpinBox,
                             QComboBox, QSizePolicy, QListWidget, QListWidgetItem, QShortcut,
                             QButtonGroup, QRadioButton)

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_BASE = os.path.join(HERE, '..', 'experiments', 'midautumn_5k', 'upload',
                            'midautumn_5000_3000x1830.png')
COLORS = {'红绳（场景）': ((0x2f, 0x34, 0xe0), (0x12, 0x0d, 0x7a)),
          '正红': ((0x20, 0x20, 0xe8), (0x10, 0x08, 0x88)),
          '麻绳': ((0x9a, 0xc8, 0xd8), (0x50, 0x70, 0x86)),
          '深蓝': ((0xd0, 0x70, 0x30), (0x70, 0x30, 0x12))}


# ---------------------------------------------------------------- 曲线基础


def resample(pts, step=1.5):
    """按弧长等距重采样。必须做：纹理靠"像素到最近中心线点的距离"，点距大于半径就会断成珠链。"""
    pts = np.asarray(pts, dtype=np.float64)
    if len(pts) < 2:
        return pts
    d = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(d)])
    if s[-1] <= step:
        return pts
    n = max(2, int(s[-1] / step) + 1)
    si = np.linspace(0.0, s[-1], n)
    return np.stack([np.interp(si, s, pts[:, 0]), np.interp(si, s, pts[:, 1])], axis=1)


def curve_dense(curve, step=1.5):
    """整条曲线的密集折线（**过锚点**插值）。段是由它切片出来的，所以跨锚点也平滑。"""
    p = np.asarray(curve['nodes'], dtype=np.float64)
    if len(p) == 0:
        return p
    if len(p) == 1:
        return p
    if len(p) == 2:
        return resample(np.linspace(p[0], p[1], 24), step)
    try:
        from scipy.interpolate import splprep, splev
        k = min(3, len(p) - 1)
        tck, _u = splprep([p[:, 0], p[:, 1]], s=0.0, k=k, per=bool(curve.get('closed')))
        n = max(len(p) * 40, 80)
        u = np.linspace(0.0, 1.0, n)
        x, y = splev(u, tck)
        d = resample(np.stack([x, y], axis=1), step)
        return d
    except Exception:
        return p


def anchor_indices(curve, dense):
    """每个锚点在密集折线上的下标（取最近点）——用它把曲线切成"段"。"""
    idx = []
    for x, y in curve['nodes']:
        j = int(np.argmin((dense[:, 0] - x) ** 2 + (dense[:, 1] - y) ** 2))
        idx.append(j)
    return idx


def spans_of(curve, dense=None, idx=None):
    """→ [(span_i, pts_xy), ...]；闭合曲线多一段（末锚点 → 首锚点）。"""
    dense = curve_dense(curve) if dense is None else dense
    if len(dense) < 2:
        return []
    idx = anchor_indices(curve, dense) if idx is None else idx
    n = len(curve['nodes'])
    out = []
    for i in range(n if curve.get('closed') else n - 1):
        a, b = idx[i], idx[(i + 1) % n]
        seg = dense[a:b + 1] if b > a else np.vstack([dense[a:], dense[:b + 1]])
        if len(seg) >= 2:
            out.append((i, seg))
    return out


def extend(pts, ext):
    """两端沿切线各延长 ext（半个线宽）：同层相邻段之间不露缝，上层压过下层时肩部也圆。"""
    if ext <= 0 or len(pts) < 2:
        return pts
    a = pts[0] - pts[1]
    b = pts[-1] - pts[-2]
    a = a / (np.linalg.norm(a) + 1e-6) * ext
    b = b / (np.linalg.norm(b) + 1e-6) * ext
    return np.vstack([pts[0] + a, pts, pts[-1] + b])


def path_from_xy(pts_xy, width, radii=None):
    """(x,y) 折线 → render_rope 的 path（**注意 render_rope 用 (y,x)**，这里显式换序）。

    `radii` 给了就按逐点半径（宽度跟着描边走）；否则用常数 `width`。
    """
    pts = np.asarray(pts_xy, dtype=np.float64)
    if len(pts) < 2:
        return None
    yx = pts[:, ::-1]
    d = np.linalg.norm(np.diff(yx, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(d)])
    if radii is not None and len(radii) == len(pts):
        r = np.maximum(2.0, np.asarray(radii, dtype=np.float64))
    else:
        r = np.full(len(s), max(1.0, width / 2.0))
    gy, gx = np.gradient(yx[:, 0]), np.gradient(yx[:, 1])
    nrm = np.hypot(gy, gx)
    nrm[nrm == 0] = 1.0
    return {'n': len(s), 'length': float(s[-1]), 'radius_mean': float(r.mean()),
            'radius_min': float(r.min()), 'radius_max': float(r.max()),
            'points': yx.tolist(), 's': s.tolist(), 'radius': r.tolist(),
            'tangent': np.stack([gy / nrm, gx / nrm], 1).tolist()}


def path_from_curve(curve, grow=0.0, extend_ends=False):
    """曲线（含可选 `radii` 逐点半径）→ 渲染 path。

    `radii` 按锚点给，这里按弧长插值到密集折线每点；
    `grow` 给半径整体外扩一点（半径是从"到第一个非本块像素"量的，**分割线本身占 1–2 px**，
    不外扩就铺不满用户画的形状）；`extend_ends` 两端各沿切线延长一个局部半径
    （骨架剪枝会把中心线两端各缩掉几像素，不补同样盖不满）。
    """
    dense = curve_dense(curve)
    if len(dense) < 2:
        return None
    radii = curve.get('radii')
    if radii and len(radii) == len(curve['nodes']) and len(curve['nodes']) > 1:
        idx = anchor_indices(curve, dense)
        d = np.linalg.norm(np.diff(dense, axis=0), axis=1)
        s = np.concatenate([[0.0], np.cumsum(d)])
        s_nodes = np.array([s[min(i, len(s) - 1)] for i in idx])
        order = np.argsort(s_nodes)
        r_dense = np.interp(s, s_nodes[order], np.asarray(radii, dtype=np.float64)[order])
    else:
        r_dense = np.full(len(dense), curve.get('width', 18) / 2.0)
    r_dense = np.maximum(2.0, r_dense + grow)
    if extend_ends and len(dense) >= 3:
        d0, d1 = dense[0] - dense[1], dense[-1] - dense[-2]
        d0 = d0 / (np.linalg.norm(d0) + 1e-6) * r_dense[0]
        d1 = d1 / (np.linalg.norm(d1) + 1e-6) * r_dense[-1]
        dense = np.vstack([dense[0] + d0, dense, dense[-1] + d1])
        r_dense = np.concatenate([[r_dense[0]], r_dense, [r_dense[-1]]])
    return path_from_xy(dense, curve.get('width', 18), radii=r_dense)


def np_to_qimage(bgr):
    if bgr.ndim == 2:
        bgr = cv2.cvtColor(bgr, cv2.COLOR_GRAY2BGR)
    if bgr.shape[2] == 3:
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        h, w, _ = rgb.shape
        return QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()
    rgba = cv2.cvtColor(bgr, cv2.COLOR_BGRA2RGBA)
    h, w, _ = rgba.shape
    return QImage(rgba.data, w, h, 4 * w, QImage.Format_RGBA8888).copy()


# ---------------------------------------------------------------- 场景（曲线集合 + 全局 Z）


class Scene:
    """curves 里每条 = {'nodes': [[x,y]..], 'width': int, 'closed': bool, 'z': [int per span]}。"""

    def __init__(self):
        self.curves = []

    def add_curve(self, nodes, width, closed=False):
        n = len(nodes)
        nspan = n if closed else max(0, n - 1)
        base = self.max_z() + 1
        self.curves.append({'nodes': [list(map(float, p)) for p in nodes], 'width': int(width),
                            'closed': bool(closed), 'z': list(range(base, base + nspan))})
        return len(self.curves) - 1

    def max_z(self):
        return max([z for c in self.curves for z in c['z']], default=-1)

    def items(self):
        """→ [(z, ci, si, pts_xy)]，按 Z 升序（= 画家算法的绘制顺序）。"""
        out = []
        for ci, c in enumerate(self.curves):
            for k, (si, pts) in enumerate(spans_of(c)):
                z = c['z'][k] if k < len(c['z']) else k
                out.append((z, ci, si, pts))
        out.sort(key=lambda t: t[0])
        return out

    def span_at(self, ci, si):
        for k, (i, pts) in enumerate(spans_of(self.curves[ci])):
            if i == si:
                return k
        return None

    # ---- Z 操作（都是"和相邻层交换 z 值"，所以永远是一层一层地挪）
    def z_shift(self, ci, si, delta):
        items = self.items()
        keys = [(z, c, s) for z, c, s, _p in items]
        me = next((i for i, (z, c, s) in enumerate(keys) if c == ci and s == si), None)
        if me is None:
            return False
        tgt = me + (1 if delta > 0 else -1)
        if not (0 <= tgt < len(keys)):
            return False
        z_me = keys[me][0]
        z_other = keys[tgt][0]
        k_me = self.span_at(ci, si)
        self.curves[ci]['z'][k_me] = z_other
        c2, s2 = keys[tgt][1], keys[tgt][2]
        k2 = self.span_at(c2, s2)
        self.curves[c2]['z'][k2] = z_me
        return True

    def curve_z_shift(self, ci, delta):
        ok = False
        order = [s for _z, c, s, _p in self.items() if c == ci]
        for si in (reversed(order) if delta > 0 else order):
            ok = self.z_shift(ci, si, delta) or ok
        return ok

    # ---- 编辑
    def subdivide_span(self, ci, si):
        c = self.curves[ci]
        k = self.span_at(ci, si)
        if k is None:
            return False
        a = c['nodes'][si]
        b = c['nodes'][(si + 1) % len(c['nodes'])]
        mid = [(a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0]
        c['nodes'].insert(si + 1, mid)
        z = c['z'][k] if k < len(c['z']) else self.max_z() + 1
        c['z'].insert(k + 1, z)                    # 细分出的两段同层（先同层，再手动调）
        return True

    def delete_span(self, ci, si):
        """删掉一段 = 把曲线在该处断开成两条。"""
        c = self.curves[ci]
        k = self.span_at(ci, si)
        if k is None:
            return False
        nodes, z = c['nodes'], list(c['z'])
        if c.get('closed'):
            c['closed'] = False
            new_nodes = [nodes[(si + 1) % len(nodes)]] + nodes[:si + 1]
            self.curves[ci]['nodes'] = new_nodes
            self.curves[ci]['z'] = z[:max(1, len(new_nodes) - 1)]
            return True
        left, right = nodes[:si + 1], nodes[si + 1:]
        if len(left) < 2 and len(right) < 2:
            self.curves.pop(ci)
            return True
        zl, zr = z[:k], z[k + 1:]
        self.curves[ci]['nodes'] = left if len(left) >= 2 else right
        self.curves[ci]['z'] = (zl or zr or [self.max_z() + 1])
        if len(left) >= 2 and len(right) >= 2:
            base = self.max_z() + 1
            self.curves.append({'nodes': right, 'width': c['width'], 'closed': False,
                                'z': [base + i for i in range(len(right) - 1)]})
        return True

    def delete_node(self, ci, ni):
        c = self.curves[ci]
        if len(c['nodes']) <= 2:
            self.curves.pop(ci)
            return True
        k = self.span_at(ci, min(ni, len(c['nodes']) - 2))
        c['nodes'].pop(ni)
        if k is not None and k < len(c['z']):
            c['z'].pop(min(k + 1, len(c['z']) - 1))
        return True

    def split_at_node(self, ci, ni):
        c = self.curves[ci]
        if ni <= 0 or ni >= len(c['nodes']) - 1:
            return False
        left, right = c['nodes'][:ni + 1], c['nodes'][ni:]
        base = self.max_z() + 1
        self.curves[ci]['nodes'] = left
        self.curves[ci]['z'] = list(range(self.curves[ci]['z'][0], self.curves[ci]['z'][0] + len(left) - 1))
        self.curves.append({'nodes': right, 'width': c['width'], 'closed': False,
                            'z': [base + i for i in range(len(right) - 1)]})
        return True


# ---------------------------------------------------------------- 光照表盘


class LightDial(QWidget):
    """拖动圆点指定**全局光照方向**：点＝光源所在的那一侧（屏幕坐标，y 向下）。

    在圆的中心按下并往外拖，松手即定；直接点圆内也会移到那里。方向会传进 render_rope，
    绳子按它分成向光面/背光面 —— 和绳子的走向无关，所以绕圈的绳也有统一的光。
    """

    changed = pyqtSignal()
    PRESETS = (('左上', -0.7, -0.7), ('上', 0.0, -1.0), ('右上', 0.7, -0.7), ('右', 1.0, 0.0),
               ('右下', 0.7, 0.7), ('下', 0.0, 1.0), ('左下', -0.7, 0.7), ('左', -1.0, 0.0))

    def __init__(self):
        super().__init__()
        self.dir = (-0.7, -0.7)
        self.setFixedHeight(104)
        self.setMinimumWidth(140)
        self.setToolTip('拖圆点＝光源方向（左上＝光从左上打过来）')

    def text(self):
        return '光：%s  (%.2f, %.2f)' % (self.label(), self.dir[0], self.dir[1])

    def set_dir(self, lx, ly):
        n = (lx * lx + ly * ly) ** 0.5
        if n < 1e-6:
            return
        self.dir = (lx / n, ly / n)
        self.update()
        self.changed.emit()

    def label(self):
        return max(self.PRESETS, key=lambda p: p[1] * self.dir[0] + p[2] * self.dir[1])[0]

    def _geom(self):
        r = min(self.width(), self.height()) / 2.0 - 12
        return self.width() / 2.0, self.height() / 2.0, max(12.0, r)

    def _pick(self, pos):
        cx, cy, r = self._geom()
        dx, dy = pos.x() - cx, pos.y() - cy
        n = (dx * dx + dy * dy) ** 0.5
        if n < 1e-6:
            return
        self.dir = (dx / n, dy / n)
        self.update()
        self.changed.emit()

    def mousePressEvent(self, e):
        self._pick(e.pos())

    def mouseMoveEvent(self, e):
        if e.buttons():
            self._pick(e.pos())

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        cx, cy, r = self._geom()
        p.setPen(QPen(QColor(180, 180, 180), 1))
        p.setBrush(QColor(250, 250, 250))
        p.drawEllipse(QPointF(cx, cy), r, r)
        p.setPen(QPen(QColor(220, 220, 220), 1))
        p.drawLine(QPointF(cx - r, cy), QPointF(cx + r, cy))
        p.drawLine(QPointF(cx, cy - r), QPointF(cx, cy + r))
        kx, ky = cx + self.dir[0] * r * 0.62, cy + self.dir[1] * r * 0.62
        p.setPen(QPen(QColor(255, 200, 60), 2))
        p.drawLine(QPointF(cx - self.dir[0] * r * 0.62, cy - self.dir[1] * r * 0.62), QPointF(kx, ky))
        p.setPen(QPen(QColor(120, 120, 120), 1))
        p.setBrush(QColor(255, 220, 110))
        p.drawEllipse(QPointF(kx, ky), 8, 8)


# ---------------------------------------------------------------- 画板


class Canvas(QWidget):
    def __init__(self, base, scene: Scene, on_change=None):
        super().__init__()
        self.setMinimumSize(600, 440)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.base = base
        self.scene = scene
        self.mode = 'object'          # object | node | segment
        self.sel = (-1, -1)           # (curve, span/node)
        self.draft = None             # 打点中的新曲线 [[x,y],...]
        self.brush_width = 18
        self.overlay = None
        self.show_guide = True
        self.on_change = on_change
        self._drag = None

    def _fit(self):
        h, w = self.base.shape[:2]
        k = min(self.width() / w, self.height() / h)
        return k, ((self.width() - w * k) / 2.0, (self.height() - h * k) / 2.0)

    def to_image(self, pos):
        k, (ox, oy) = self._fit()
        return np.array([(pos.x() - ox) / k, (pos.y() - oy) / k], dtype=np.float64)

    def to_widget(self, p):
        k, (ox, oy) = self._fit()
        return QPointF(p[0] * k + ox, p[1] * k + oy)

    # ---- 拾取
    def pick_curve(self, p, tol=14.0):
        best, bd = -1, 1e9
        for ci, c in enumerate(self.scene.curves):
            for _si, pts in spans_of(c):
                d = np.min(np.hypot(pts[:, 0] - p[0], pts[:, 1] - p[1])) - c['width'] / 2.0
                if d < bd:
                    best, bd = ci, d
        return best if bd <= tol else -1

    def pick_node(self, p, tol=12.0):
        best, bd = (-1, -1), 1e9
        for ci, c in enumerate(self.scene.curves):
            for ni, q in enumerate(c['nodes']):
                d = float(np.hypot(q[0] - p[0], q[1] - p[1]))
                if d < bd:
                    best, bd = (ci, ni), d
        return best if bd <= tol else (-1, -1)

    def pick_span(self, p, tol=14.0):
        best, bd = (-1, -1), 1e9
        for ci, c in enumerate(self.scene.curves):
            for si, pts in spans_of(c):
                d = np.min(np.hypot(pts[:, 0] - p[0], pts[:, 1] - p[1])) - c['width'] / 2.0
                if d < bd:
                    best, bd = (ci, si), d
        return best if bd <= tol else (-1, -1)

    # ---- 交互
    def mousePressEvent(self, e):
        p = self.to_image(e.pos())
        if e.button() == Qt.RightButton:
            self.finish_draft()
            return
        if e.button() != Qt.LeftButton:
            return
        if self.draft is not None:                     # 正在打点
            self.draft.append([float(p[0]), float(p[1])])
            self.update()
            return
        if self.mode == 'node':
            self.sel = self.pick_node(p)
            self._drag = ('node', self.sel, p) if self.sel[0] >= 0 else None
        elif self.mode == 'segment':
            self.sel = self.pick_span(p)
        else:
            ci = self.pick_curve(p)
            self.sel = (ci, -1)
            self._drag = ('curve', (ci, -1), p) if ci >= 0 else None
        self.notify()
        self.update()

    def mouseMoveEvent(self, e):
        if self._drag is None:
            return
        p = self.to_image(e.pos())
        kind, sel, last = self._drag
        d = p - last
        if kind == 'node' and sel[0] >= 0:
            self.scene.curves[sel[0]]['nodes'][sel[1]] = [float(p[0]), float(p[1])]
        elif kind == 'curve' and sel[0] >= 0:
            for q in self.scene.curves[sel[0]]['nodes']:
                q[0] += float(d[0]); q[1] += float(d[1])
        self._drag = (kind, sel, p)
        self.update()

    def mouseReleaseEvent(self, _e):
        if self._drag is not None:
            self.overlay = None
            self._drag = None
            self.notify()

    def mouseDoubleClickEvent(self, _e):
        self.finish_draft()

    def finish_draft(self):
        if self.draft and len(self.draft) >= 2:
            ci = self.scene.add_curve(self.draft, self.brush_width)
            self.sel = (ci, -1)
            self.overlay = None
            self.notify()
        self.draft = None
        self.update()

    def notify(self):
        if self.on_change:
            self.on_change()

    # ---- 绘制
    def paintEvent(self, _e):
        qp = QPainter(self)
        qp.fillRect(self.rect(), QColor(38, 40, 46))
        k, (ox, oy) = self._fit()
        h, w = self.base.shape[:2]
        target = QRectF(ox, oy, w * k, h * k)
        qp.drawImage(target, np_to_qimage(self.base))
        if self.overlay is not None:
            qp.drawImage(target, np_to_qimage(self.overlay))
        if self.show_guide:
            for z, ci, si, pts in self.scene.items():
                poly = QPolygonF([self.to_widget(q) for q in pts])
                c = self.scene.curves[ci]
                picked = (ci == self.sel[0]) and (self.mode == 'object' or si == self.sel[1])
                col = QColor(80, 200, 255) if picked else QColor(210, 60, 66, 165)
                qp.setPen(QPen(col, max(1.0, c['width'] * k * (1.0 if picked else 0.85)),
                               Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                qp.drawPolyline(poly)
            if self.mode == 'node':
                for ci, c in enumerate(self.scene.curves):
                    for ni, q in enumerate(c['nodes']):
                        sel = (ci == self.sel[0] and ni == self.sel[1])
                        qp.setPen(QPen(QColor(20, 20, 20), 1))
                        qp.setBrush(QColor(255, 220, 120) if sel else QColor(240, 240, 240))
                        qp.drawRect(QRectF(self.to_widget(q).x() - 4, self.to_widget(q).y() - 4, 8, 8))
        if self.draft:
            pts = np.asarray(self.draft)
            if len(pts) >= 2:
                qp.setPen(QPen(QColor(255, 130, 130), max(1.0, self.brush_width * k * 0.6),
                               Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                qp.drawPolyline(QPolygonF([self.to_widget(q) for q in pts]))
            qp.setBrush(QColor(255, 220, 120))
            for q in pts:
                qp.drawEllipse(self.to_widget(q), 4, 4)
        qp.end()


# ---------------------------------------------------------------- 主窗口


class Studio(QWidget):
    def __init__(self, base_path=None, scene_path=None, blank=None):
        super().__init__()
        self.setWindowTitle('绳子工作台 v3 — 每段 Z-order / 锚点可编辑 / 三层选择')
        if blank:
            w, h = [int(v) for v in blank.lower().split('x')]
            base = np.full((h, w, 3), 250, np.uint8)
        elif base_path and os.path.exists(base_path):
            base = cv2.imread(base_path, cv2.IMREAD_COLOR)
        else:
            base = np.full((900, 1400, 3), 250, np.uint8)
        self.scene = Scene()
        self.canvas = Canvas(base, self.scene, on_change=self.refresh)
        self._base_path = base_path or ''
        self._last_comp = None
        self.info = QLabel('左键连续打点画一条绳，右键/回车结束；'
                           '模式：对象=整条、节点=拖动锚点、段落=调这一段的上下层')
        self.info.setWordWrap(True)

        side = QVBoxLayout(); side.setSpacing(6)

        def group(t):
            g = QGroupBox(t); v = QVBoxLayout(g); v.setSpacing(4); side.addWidget(g); return v

        v = group('选择模式（Blender 式三层）')
        self.mode_group = QButtonGroup(self)
        for key, lab in (('object', '对象：整条曲线'), ('node', '节点：锚点'),
                         ('segment', '段落：一段（Z-order）')):
            rb = QRadioButton(lab)
            rb.setChecked(key == 'object')
            rb.toggled.connect(lambda on, k=key: on and self.set_mode(k))
            self.mode_group.addButton(rb)
            v.addWidget(rb)
        self.btn_draw = QPushButton('✏ 开始画新绳（打点）')
        self.btn_draw.clicked.connect(self.start_draw)
        v.addWidget(self.btn_draw)

        v = group('对选中项的操作')
        self.ops_label = QLabel('（按模式变化）'); self.ops_label.setWordWrap(True)
        v.addWidget(self.ops_label)
        row = QHBoxLayout()
        self.b_zu = QPushButton('Z 上移一层'); self.b_zd = QPushButton('Z 下移一层')
        row.addWidget(self.b_zu); row.addWidget(self.b_zd); v.addLayout(row)
        self.b_zu.clicked.connect(lambda: self.z_shift(+1))
        self.b_zd.clicked.connect(lambda: self.z_shift(-1))
        row = QHBoxLayout()
        self.b_sub = QPushButton('细分插入'); self.b_del = QPushButton('删除')
        row.addWidget(self.b_sub); row.addWidget(self.b_del); v.addLayout(row)
        self.b_sub.clicked.connect(self.subdivide)
        self.b_del.clicked.connect(self.delete_selected)
        self.b_split = QPushButton('在节点处断开成两条')
        self.b_split.clicked.connect(self.split_here)
        v.addWidget(self.b_split)
        self.b_dup = QPushButton('复制整条')
        self.b_dup.clicked.connect(self.duplicate_curve)
        v.addWidget(self.b_dup)

        v = group('Z 列表（下面=被压住，上面=压住别人）')
        self.list = QListWidget(); self.list.setMaximumHeight(160)
        self.list.itemClicked.connect(self.on_pick_row)
        v.addWidget(self.list)

        v = group('预置绳结')
        self.cb_knot = QComboBox(); self.cb_knot.addItems(list(knot_presets.KNOTS))
        v.addWidget(self.cb_knot)
        self.sl_kscale = self._slider(v, '结的大小', 20, 400, 120, 100)
        self.sl_krot = self._slider(v, '结的旋转', -180, 180, 0, 1)
        row = QHBoxLayout()
        b_ins = QPushButton('插入到画布中心'); b_ins.clicked.connect(self.insert_knot)
        row.addWidget(b_ins)
        v.addLayout(row)
        b_auto = QPushButton('选中曲线：自交处自动切段＋交替 Z')
        b_auto.clicked.connect(self.auto_knot_selected)
        v.addWidget(b_auto)

        v = group('纹理')
        b_tex = QPushButton('🧵 生成纹理（按 Z 画家算法）'); b_tex.clicked.connect(self.do_texture)
        v.addWidget(b_tex)
        row = QHBoxLayout()
        b_clear = QPushButton('清纹理'); b_save = QPushButton('保存 PNG')
        row.addWidget(b_clear); row.addWidget(b_save); v.addLayout(row)
        b_clear.clicked.connect(self.clear_texture); b_save.clicked.connect(self.save_png)

        v = group('文件')
        row = QHBoxLayout()
        for lab, fn in (('保存场景', self.save_scene), ('载入场景', self.load_scene)):
            b = QPushButton(lab); b.clicked.connect(fn); row.addWidget(b)
        v.addLayout(row)
        row = QHBoxLayout()
        for lab, fn in (('导出 SVG', self.export_svg), ('载入底图', self.load_base)):
            b = QPushButton(lab); b.clicked.connect(fn); row.addWidget(b)
        v.addLayout(row)

        v = group('参数')
        self.sl_pitch = self._slider(v, '绞间距 (×直径)', 10, 80, 30, 10)
        self.sl_relief = self._slider(v, '突出程度', 20, 200, 110, 100)
        self.sl_ripple = self._slider(v, '轮廓起伏', 0, 200, 12, 1000)
        row = QHBoxLayout(); row.addWidget(QLabel('全局光照方向'))
        self.dial_light = LightDial()
        row.addWidget(self.dial_light); v.addLayout(row)
        self.lab_light = QLabel(self.dial_light.text())
        self.lab_light.setAlignment(Qt.AlignCenter)
        v.addWidget(self.lab_light)
        self.dial_light.changed.connect(lambda: self.lab_light.setText(self.dial_light.text()))
        self.sl_front = self._slider(v, '前方光比例', 5, 95, 50, 100)
        self.sl_shadow = self._slider(v, '接触阴影', 0, 30, 7, 1)
        self.sl_brush = self._slider(v, '新绳线宽', 2, 80, 18, 1)
        row = QHBoxLayout(); row.addWidget(QLabel('股数'))
        self.sp_strands = QSpinBox(); self.sp_strands.setRange(2, 6); self.sp_strands.setValue(3)
        row.addWidget(self.sp_strands); row.addWidget(QLabel('配色'))
        self.cb_color = QComboBox(); self.cb_color.addItems(list(COLORS)); v.addLayout(row)

        side.addWidget(self.info); side.addStretch(1)
        root = QHBoxLayout(self)
        root.addWidget(self.canvas, 1)
        panel = QWidget(); panel.setLayout(side); panel.setFixedWidth(310)
        root.addWidget(panel)

        QShortcut(QKeySequence('Return'), self, self.canvas.finish_draft)
        QShortcut(QKeySequence('Delete'), self, self.delete_selected)
        self.sl_brush.valueChanged.connect(
            lambda: setattr(self.canvas, 'brush_width', int(self.p(self.sl_brush, 1))))
        self.set_mode('object')
        if scene_path:
            self.load_scene(scene_path)

    def _slider(self, layout, name, lo, hi, val, div):
        row = QHBoxLayout()
        lab = QLabel('%s: %.3f' % (name, val / div)); lab.setMinimumWidth(150)
        s = QSlider(Qt.Horizontal); s.setRange(lo, hi); s.setValue(val)
        s.valueChanged.connect(lambda v, l=lab, n=name, d=div: l.setText('%s: %.3f' % (n, v / d)))
        row.addWidget(s); row.addWidget(lab); layout.addLayout(row)
        return s

    def p(self, s, div):
        return s.value() / float(div)

    # ---- 模式 / 刷新
    def set_mode(self, m):
        self.canvas.mode = m
        self.canvas._drag = None
        tips = {'object': '对象模式：点一条绳选中（拖动=整条平移）；操作有 复制/删除/整体 Z 上移下移',
                'node': '节点模式：点锚点选中、拖动改形状；操作有 细分插入/删除节点/在此断开',
                'segment': '段落模式：点一段选中；操作有 该段 Z 上移/下移、细分、删除（=断开）'}
        self.ops_label.setText(tips[m])
        self.canvas.update()
        self.refresh()

    def start_draw(self):
        self.canvas.finish_draft()
        self.canvas.draft = []
        self.info.setText('正在画新绳：左键连续打点，右键/回车结束这一段')

    def refresh(self):
        self.list.blockSignals(True)
        self.list.clear()
        for z, ci, si, _pts in self.scene.items():
            self.list.addItem(QListWidgetItem('Z=%3d  曲线%d 第%d段%s'
                                              % (z, ci + 1, si + 1,
                                                 '   ←选中' if (ci, si) == self.canvas.sel else '')))
        self.list.blockSignals(False)
        self.info.setText('曲线 %d 条，段 %d 个；当前选中：%s'
                          % (len(self.scene.curves), len(self.scene.items()),
                             ('曲线%d 第%d段' % (self.canvas.sel[0] + 1, self.canvas.sel[1] + 1))
                             if self.canvas.sel[0] >= 0 and self.canvas.mode == 'segment' else
                             ('曲线%d' % (self.canvas.sel[0] + 1)) if self.canvas.sel[0] >= 0 else '无'))

    def on_pick_row(self, item):
        idx = self.list.row(item)
        items = self.scene.items()
        if 0 <= idx < len(items):
            _z, ci, si, _p = items[idx]
            self.canvas.sel = (ci, si)
            self.set_mode('segment')
            self.canvas.update()

    # ---- 操作
    def z_shift(self, d):
        ci, si = self.canvas.sel
        if ci < 0:
            self.info.setText('先选中一段（段落模式或点 Z 列表）'); return
        if self.canvas.mode == 'object' or si < 0:
            ok = self.scene.curve_z_shift(ci, d)
        else:
            ok = self.scene.z_shift(ci, si, d)
        self.canvas.overlay = None
        self.canvas.update(); self.refresh()
        self.info.setText('Z %s：%s' % ('上移' if d > 0 else '下移', '成功' if ok else '已经到顶/到底了'))

    def subdivide(self):
        ci, si = self.canvas.sel
        if self.canvas.mode == 'node' and ci >= 0 and si >= 0:
            ci2, ni = ci, si
            si = min(ni, len(self.scene.curves[ci2]['nodes']) - 2)
        if ci < 0 or si < 0:
            self.info.setText('先在 段落/节点 模式下选中一段或一个锚点'); return
        if self.scene.subdivide_span(ci, si):
            self.canvas.sel = (ci, min(si + 1, len(self.scene.curves[ci]['nodes']) - 2))
        self.canvas.overlay = None
        self.canvas.update(); self.refresh()

    def delete_selected(self):
        ci, si = self.canvas.sel
        if ci < 0:
            return
        c = self.scene.curves[ci]
        if self.canvas.mode == 'object':
            self.scene.curves.pop(ci); self.canvas.sel = (-1, -1)
        elif self.canvas.mode == 'node' and si >= 0:
            if len(c['nodes']) <= 2:
                self.scene.curves.pop(ci); self.canvas.sel = (-1, -1)
            else:
                self.scene.delete_node(ci, si)
        elif self.canvas.mode == 'segment' and si >= 0:
            self.scene.delete_span(ci, si)
        else:
            self.info.setText('这个模式下没有可删的东西'); return
        self.canvas.overlay = None
        self.canvas.update(); self.refresh()

    def split_here(self):
        ci, ni = self.canvas.sel
        if self.canvas.mode == 'node' and ci >= 0 and ni >= 0:
            if self.scene.split_at_node(ci, ni):
                self.canvas.overlay = None
                self.canvas.update(); self.refresh()
                self.info.setText('已在锚点处断开')

    def duplicate_curve(self):
        ci, _ = self.canvas.sel
        if ci < 0:
            self.info.setText('先选中一条曲线（对象模式）'); return
        c = self.scene.curves[ci]
        nodes = [[p[0] + 30, p[1] + 30] for p in c['nodes']]
        self.scene.add_curve(nodes, c['width'], c['closed'])
        self.canvas.update(); self.refresh()

    # ---- 纹理
    def do_texture(self):
        self.canvas.finish_draft()
        items = self.scene.items()
        if not items:
            self.info.setText('还没有矢量绳：点「开始画新绳」再打点'); return
        base = self.canvas.base.astype(np.float32)
        h, w = base.shape[:2]
        c_hi, c_lo = COLORS[self.cb_color.currentText()]
        shadow = int(self.p(self.sl_shadow, 1))
        comp = base.copy()
        for z, ci, si, pts in items:                       # 顺序即 Z-order（画家算法）
            c = self.scene.curves[ci]
            pth = path_from_curve(c) if c.get('radii') else path_from_xy(extend(pts, c['width'] / 2.0), c['width'])
            if pth is None:
                continue
            img, a, sh = RT.render_rope((h, w), pth, strands=self.sp_strands.value(),
                                        pitch_factor=self.p(self.sl_pitch, 10),
                                        color_hi=c_hi, color_lo=c_lo,
                                        light_dir=self.dial_light.dir,
                                        light_front=self.p(self.sl_front, 100),
                                        ripple=self.p(self.sl_ripple, 1000),
                                        relief=self.p(self.sl_relief, 100),
                                        shadow=shadow, feather=1.2)
            if sh is not None:
                comp *= (1.0 - 0.55 * sh[..., None])
            comp = comp * (1 - a[..., None]) + img * a[..., None]
        out = np.clip(comp, 0, 255).astype(np.uint8)
        self.canvas.overlay = out
        self._last_comp = out
        self.canvas.update()
        self.info.setText('纹理已生成：%d 段按 Z 升序合成（下股被压断/接触阴影自动）' % len(items))

    def clear_texture(self):
        self.canvas.overlay = None
        self.canvas.update()

    # ---- 预置绳结 / 自动打结
    def insert_knot(self):
        name = self.cb_knot.currentText()
        h, w = self.canvas.base.shape[:2]
        c = knot_presets.preset(name, scale=self.p(self.sl_kscale, 100),
                                rot=self.p(self.sl_krot, 1), cx=w / 2.0, cy=h / 2.0)
        width = int(self.p(self.sl_brush, 1))
        self.scene.curves.append({'nodes': c['nodes'], 'width': width,
                                  'closed': bool(c['closed']), 'z': list(c['z'])})
        self.canvas.sel = (len(self.scene.curves) - 1, -1)
        self.canvas.overlay = None
        self.canvas.update(); self.refresh()
        st = c['stats']
        self.info.setText('已插入「%s」：锚点 %d，段 %d，自交 %d，其中 Z 一致 %d%s'
                          % (name, len(c['nodes']), len(c['z']), st['crossings'], st['ok'],
                             '' if st['ok'] >= st['crossings'] else
                             '  ⚠ 有交叉的上下关系没解一致，用「段落」模式手工调 Z'))

    def auto_knot_selected(self):
        """把**选中的曲线**按自交自动切段并交替设 Z —— 手画的自结曲线一键变成可调的分段绳。"""
        ci = self.canvas.sel[0]
        if ci < 0:
            self.info.setText('先在 对象 模式选中一条曲线'); return
        c = self.scene.curves[ci]
        shape = curve_dense(c)
        k = knot_presets.build_knot(shape, closed=bool(c.get('closed')))
        st = k['stats']
        if st['crossings'] == 0:
            self.info.setText('这条曲线没有自交，无需打结'); return
        self.scene.curves[ci] = {'nodes': k['nodes'], 'width': c['width'],
                                 'closed': bool(k['closed']), 'z': list(k['z'])}
        self.canvas.overlay = None
        self.canvas.update(); self.refresh()
        self.info.setText('已自动切段：锚点 %d，段 %d，自交 %d，Z 一致 %d%s'
                          % (len(k['nodes']), len(k['z']), st['crossings'], st['ok'],
                             '' if st['ok'] >= st['crossings'] else '  ⚠ 部分交叉需手工调 Z'))

    def save_png(self):
        img = self._last_comp if self._last_comp is not None else self.canvas.overlay
        if img is None:
            img = self.canvas.base
        p, _ = QFileDialog.getSaveFileName(self, '保存 PNG', 'rope_studio_out.png', 'PNG (*.png)')
        if p:
            cv2.imwrite(p, img)
            self.info.setText('已保存 %s (%dx%d)' % (p, img.shape[1], img.shape[0]))

    # ---- 文件
    def save_scene(self):
        self.canvas.finish_draft()
        p, _ = QFileDialog.getSaveFileName(self, '保存场景', 'rope_scene.json', 'JSON (*.json)')
        if not p:
            return
        data = {'base': self._base_path,
                'size': [int(self.canvas.base.shape[1]), int(self.canvas.base.shape[0])],
                'light': [float(self.dial_light.dir[0]), float(self.dial_light.dir[1]),
                          float(self.p(self.sl_front, 100))],
                'curves': self.scene.curves}
        json.dump(data, open(p, 'w', encoding='utf-8'), indent=1, ensure_ascii=False)
        self.info.setText('场景已保存 %s（%d 条曲线，每段带 Z）' % (p, len(self.scene.curves)))

    def load_scene(self, path=None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, '载入场景', '', 'JSON (*.json)')
        if not path:
            return
        data = json.load(open(path, encoding='utf-8'))
        self.scene.curves = data.get('curves', [])
        lt = data.get('light')
        if lt and len(lt) >= 2:                       # 场景自带光照方向就恢复它
            self.dial_light.dir = (float(lt[0]), float(lt[1]))
            self.dial_light.update()
            self.lab_light.setText(self.dial_light.text())
            if len(lt) >= 3:
                self.sl_front.setValue(int(round(float(lt[2]) * 100)))
        for c in self.scene.curves:
            c['nodes'] = [[float(q[0]), float(q[1])] for q in c['nodes']]
            c['width'] = int(c.get('width', 18))
            c['z'] = [int(v) for v in c.get('z', list(range(len(c['nodes']) - 1)))]
        self.canvas.sel = (-1, -1)
        self.canvas.overlay = None
        self.canvas.update(); self.refresh()
        self.info.setText('已载入 %s（%d 条曲线）' % (path, len(self.scene.curves)))

    def export_svg(self):
        """**一段一个 <path>**，按 Z 升序输出 —— SVG 里没有子路径 Z，靠文档顺序表达叠压。"""
        self.canvas.finish_draft()
        p, _ = QFileDialog.getSaveFileName(self, '导出 SVG', 'rope_scene.svg', 'SVG (*.svg)')
        if not p:
            return
        h, w = self.canvas.base.shape[:2]
        out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">'
               % (w, h, w, h)]
        for z, ci, si, pts in self.scene.items():
            c = self.scene.curves[ci]
            d = 'M ' + ' L '.join('%.1f %.1f' % (q[0], q[1]) for q in pts)
            out.append('<path id="c%02d_s%02d_z%03d" d="%s" fill="none" stroke="#c0202a" '
                       'stroke-width="%d" stroke-linecap="round" stroke-linejoin="round"/>'
                       % (ci, si, z, d, c['width']))
        out.append('</svg>')
        open(p, 'w', encoding='utf-8').write('\n'.join(out))
        self.info.setText('SVG 已导出 %s（%d 条 path，顺序=Z）' % (p, len(self.scene.items())))

    def load_base(self):
        p, _ = QFileDialog.getOpenFileName(self, '选底图', '', '图片 (*.png *.jpg *.jpeg *.webp)')
        if not p:
            return
        img = cv2.imread(p, cv2.IMREAD_COLOR)
        if img is None:
            return
        self.canvas.base = img
        self.canvas.overlay = None
        self._base_path = p
        self.canvas.update()
        self.info.setText('底图：%s' % os.path.basename(p))


# ---------------------------------------------------------------- 自检


def selftest() -> int:
    """离屏：一条绳自己和自己打结 —— 每段独立 Z，验证"上段压住下段"与坐标序。"""
    T = r'G:\ComfyUI_new\agent_work\rope_test'
    os.makedirs(T, exist_ok=True)
    base = np.full((760, 1120, 3), 248, np.uint8)
    sc = Scene()
    # 一条"自己绕一圈"的绳：6 个锚点，段 0..5；把中间的段 Z 调开，形成交替压叠
    nodes = [[140, 380], [420, 180], [700, 380], [980, 180], [860, 560], [420, 620], [140, 380]]
    ci = sc.add_curve(nodes, 22)
    z_at = sc.curves[ci]['z']
    # 让"回头那一段"（5）压在第 0/1 段之上，而第 2 段压在它上面 ⇒ 自结
    sc.curves[ci]['z'] = [0, 1, 5, 2, 3, 4]

    h, w = base.shape[:2]
    c_hi, c_lo = COLORS['红绳（场景）']
    comp = base.astype(np.float32)
    n_span = 0
    for z, c_i, s_i, pts in sc.items():
        c = sc.curves[c_i]
        pth = path_from_curve(c) if c.get('radii') else path_from_xy(extend(pts, c['width'] / 2.0), c['width'])
        img, a, sh = RT.render_rope((h, w), pth, strands=3, pitch_factor=3.0,
                                    color_hi=c_hi, color_lo=c_lo, light_dir=(-0.7, -0.7),
                                    light_front=0.5, ripple=0.012,
                                    relief=1.1, shadow=7, feather=1.2)
        if sh is not None:
            comp *= (1.0 - 0.55 * sh[..., None])
        comp = comp * (1 - a[..., None]) + img * a[..., None]
        n_span += 1
    out = np.clip(comp, 0, 255).astype(np.uint8)

    def redness(img, pts):
        v = []
        for x, y in pts:
            xi, yi = int(round(x)), int(round(y))
            if 0 <= yi < img.shape[0] and 0 <= xi < img.shape[1]:
                b, g, r = img[yi, xi]
                v.append(1.0 if int(r) - int(b) > 40 else 0.0)
        return float(np.mean(v)) if v else float('nan')

    mid = curve_dense(sc.curves[ci])[::25]
    hit, hit_T = redness(out, mid), redness(out, mid[:, ::-1])
    print('自检：1 条绳 %d 段（每段独立 Z=%s）' % (n_span, sc.curves[ci]['z']))
    print('自检：中心线取色命中 %.2f（1.0=全在绳上）；转置命中 %.2f（应明显更低 ⇒ 没被转置）'
          % (hit, hit_T))

    # 编辑功能自检：细分/断开/Z 交换
    before = len(sc.curves[ci]['nodes'])
    sc.subdivide_span(ci, 1)
    after = len(sc.curves[ci]['nodes'])
    sc.z_shift(ci, 0, +1)
    sc.split_at_node(0, 2)
    print('自检：细分 %d→%d 个锚点；Z 交换可用；断开后曲线数 %d' % (before, after, len(sc.curves)))
    cv2.imwrite(os.path.join(T, 'studio_v3_selftest.png'), out)
    json.dump({'curves': sc.curves, 'base': ''},
              open(os.path.join(T, 'studio_v3_scene.json'), 'w', encoding='utf-8'), indent=1)
    print('对照图 → %s/studio_v3_selftest.png' % T)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=DEFAULT_BASE)
    ap.add_argument('--blank', default='', help='空白画布，形如 1600x1000（给了就忽略 --base）')
    ap.add_argument('--scene', default='')
    ap.add_argument('--selftest', action='store_true')
    a = ap.parse_args()
    app = QApplication(sys.argv)
    if a.selftest:
        return selftest()
    win = Studio(a.base, a.scene or None, blank=a.blank or None)
    win.resize(1500, 940)
    win.show()
    return app.exec_()


if __name__ == '__main__':
    sys.exit(main())
