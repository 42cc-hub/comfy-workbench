#!/usr/bin/env python3
"""墨的物理：一套**共用**的宣纸/笔法算子，让「排版的字」和「程序的墨绳」像同一只手画的。

为什么需要这个模块（2026-09-28 实测结论）：
  · 两栈都不懂「绳 = 一笔」：Anima 把绳子画成实心墨带＋滴痕，IL+水墨 LoRA 画成**真绳子**
    （圆柱明暗、绞股高光）—— 前者是墨不是绳，后者是绳不是墨；
  · 而字是我们自己用方正舒体排的（AI 伪书法不可读，用户明令禁止），
    于是画面里必然并置"排版字"与"程序绳"两种来源 —— 不共用同一套墨的物理，必然看出两只手。

三个分离的物理过程，缺一个就不像墨：
  ① **渗（bleed）**：墨在纸纤维里横向走，笔画外缘有一圈淡到几乎没有的晕 —— 它是宣纸的特征，
     没有它笔画就是"贴上去的矢量图形"；
  ② **飞白（dry brush）**：笔速快/墨少处，笔毫只擦到纸的凸起，留下**顺笔方向**的断续白丝。
     ⚠ 必须是**各向异性**的：沿笔画方向拉长的噪声。各向同性的噪声只会让笔画变成"砂纸"；
  ③ **吸（absorption）**：纸不吃墨的地方留白，所以墨的浓淡要乘上纸的纤维场，
     墨色不是纯黑（实测直接 #000 就是印刷不是书写）。

作用在两个来源上：
  · 排版字：字形蒙版（PIL 渲染）当 alpha/密度 → 同一套算子；
  · 程序绳：用 rope_texture 的圆柱明暗当**墨的浓淡**（股缝＝浓墨、股脊高光＝飞白），
    再叠同样的渗/飞白/吸 —— 于是绳子自己就变成了"一笔画出来的"。

子命令：
    calli  --text 墨自硯中出 [--vertical] --out D/calli.png
    rope   --curve "x,y;x,y;..." --width 26  或  --path D/rope_path.json
    strip  --a D/calli.png --b D/rope.png --out D/strip.png   （验收条：字与绳）
三个子命令都写 `<out>_raw.png`（**关掉物理**的版本），验收就是拿 raw 与成品并看：
raw 是矢量图形，成品是墨。

例：
    python ink_physics.py calli --text 墨自硯中出 --size 260 --out out_ink/calli.png
    python ink_physics.py rope --curve "200,120;320,300;260,560;420,760" --width 30 \
        --out out_ink/rope.png
"""
from __future__ import annotations

import argparse
import math
import os
import sys

import cv2
import numpy as np

# ---------------------------------------------------------------- 噪声


def _noise(shape, seed: int, res: float) -> np.ndarray:
    rng = np.random.default_rng(int(seed))
    n = max(2, int(round(res)))
    small = rng.random((n, n), dtype=np.float32)
    return cv2.resize(small, (shape[1], shape[0]), interpolation=cv2.INTER_CUBIC)


def fbm(shape, seed: int = 0, octaves: int = 5, base: float = 4.0,
        gain: float = 0.5, lacunarity: float = 2.0) -> np.ndarray:
    """分形噪声 0..1。用"小随机场放大"而不是逐像素叠加 —— 全向量化，1 MP 约 10 ms。"""
    out = np.zeros(shape, np.float32)
    amp, tot, res = 1.0, 0.0, float(base)
    for o in range(max(1, octaves)):
        out += amp * _noise(shape, seed * 131 + o * 17 + 1, res)
        tot += amp
        amp *= gain
        res *= lacunarity
    return np.clip(out / max(tot, 1e-6), 0.0, 1.0)


# ---------------------------------------------------------------- 纸


def paper(shape, seed: int = 0, tone: float = 0.955, mottle: float = 0.045,
          fiber: float = 0.30) -> np.ndarray:
    """宣纸底：低频云斑（纸浆不匀）＋高频纤维。返回 float32 灰度 0..1。"""
    lo = fbm(shape, seed=seed + 7, octaves=4, base=3.0)
    hi = fbm(shape, seed=seed + 23, octaves=3, base=220.0, gain=0.6)
    p = tone + mottle * (lo - 0.5) + fiber * 0.06 * (hi - 0.5)
    return np.clip(p, 0.0, 1.0).astype(np.float32)


def _fiber_hf(shape, seed: int) -> np.ndarray:
    """纸的吸水纤维场：高频、略拉长（宣纸有帘纹方向）。"""
    n = fbm(shape, seed=seed + 91, octaves=3, base=180.0, gain=0.65)
    return cv2.GaussianBlur(n, (0, 0), 0.7)


# ---------------------------------------------------------------- 笔的方向场


def stroke_direction(alpha: np.ndarray, sigma: float = 3.0, win: int = 15):
    """从笔画蒙版估计**沿笔方向**的单位向量场 (dx, dy)。返回 (dx, dy)。

    用结构张量：边缘处梯度方向＝跨笔方向，取与其垂直的那个＝顺笔方向。
    ⚠ 不能用"梯度向量的垂线"：笔画**中央**梯度为 0，方向会烂掉；结构张量在中央仍然是
    定义良好的**朝向**（它是二阶量），细长的绳/笔画正中也能给出正确方向。
    主导特征向量角 φ 满足 tan2φ = 2Jxy/(Jxx−Jyy)，那是跨笔方向 ⇒ 顺笔 = φ+90°。
    """
    a = cv2.GaussianBlur(alpha.astype(np.float32), (0, 0), max(sigma, 1e-3))
    gx = cv2.Sobel(a, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(a, cv2.CV_32F, 0, 1, ksize=3)
    k = (max(3, int(win)) | 1, max(3, int(win)) | 1)
    jxx = cv2.blur(gx * gx, k)
    jyy = cv2.blur(gy * gy, k)
    jxy = cv2.blur(gx * gy, k)
    phi = 0.5 * np.arctan2(2.0 * jxy, jxx - jyy)       # 跨笔方向
    return -np.sin(phi), np.cos(phi)                    # 顺笔方向 = φ + 90°


# ---------------------------------------------------------------- ① 渗


def bleed(alpha: np.ndarray, radius: float = 7.0, amount: float = 0.30,
          seed: int = 0, refuse: float = 0.75) -> np.ndarray:
    """笔画外缘的墨晕（宣纸里墨会横向走）。

    `refuse` 是"纸的抵抗"：晕的强弱乘一层低频场，于是晕的边界是**不规则**的 ——
    均匀的 blur 会给出一个完全规整的轮廓，一眼假。
    """
    a = alpha.astype(np.float32)
    r = max(1.0, float(radius))
    fog = cv2.GaussianBlur(a, (0, 0), r)
    # 只保留笔画外的部分（内部另有浓度，不重复加）
    halo = np.clip(fog - a, 0.0, 1.0)
    resist = 0.55 + 0.90 * fbm(a.shape, seed=seed + 5, octaves=4, base=6.0)
    halo = halo * resist * float(amount) * float(refuse)
    # 远处的晕按距离衰减（否则 blur 的长尾在整张纸上留灰雾）
    return np.clip(halo, 0.0, 1.0).astype(np.float32)


# ---------------------------------------------------------------- ② 飞白


def dry_brush(alpha: np.ndarray, seed: int = 0, strength: float = 0.50,
              smear: float = None, taps: int = 9, thresh: float = 0.52,
              ridge: float = 0.0, base: float = None) -> np.ndarray:
    """顺笔方向的断续白丝，返回**乘数**（1 = 完全着墨，低 = 露纸）。

    做法：把各向同性噪声沿方向场**多次位移采样后平均** ⇒ 沿笔方向被拉长的各向异性场，
    再取高阈值段当"笔毫跳开"的地方。位移采样用 cv2.remap，全向量化。

    ⚠ 阈值必须建在**标准化后的场**上（z 分）。第一版直接对 0..1 的 fbm 取 0.52 阈值：
    沿方向平均 9 次会把方差压到几乎为 0（均值恒在 0.5 附近），于是 `fb≡0`，
    飞白根本没发生（实测成品与 raw 的差异 < 0.5% 灰度）。按 z 取阈值则与平滑程度无关，
    固定比例的笔触被"跳开"。

    ⚠ `smear`/`base` 不给就**按笔画自身宽度自动定**（2026-09-28 演示暴露的问题）：
    原先两者是常数，于是 86 px 宽的扫笔被同一套参数打出 60 px 的大块白斑（像折纸），
    而 20 px 的细笔又完全没有飞白 —— 同一支笔在不同粗细上表现完全不同。
    自动规则：设半宽 `hw`，则沿笔位移 `smear ≈ 0.30·hw`（条纹长度 ≈ 3 倍笔宽），
    噪声特征尺度 ≈ `0.12·笔宽`（即条纹**间距**），换算成 fbm 的分辨率参数即
    `base ≈ 画面长边 / 间距`。这样"白丝间距是笔宽的十分之一"对任何粗细都成立。
    """
    h, w = alpha.shape
    if smear is None or base is None:
        hw = float(cv2.distanceTransform((alpha > 0.5).astype(np.uint8),
                                         cv2.DIST_L2, 5).max())
        hw = max(2.0, hw)
        width = 2.0 * hw
        if smear is None:
            smear = max(2.0, 0.30 * hw)
        if base is None:
            base = float(np.clip(max(h, w) / max(1e-6, 0.12 * width), 20.0, 220.0))
    dx, dy = stroke_direction(alpha)
    n = fbm((h, w), seed=seed + 31, octaves=4, base=base)
    ys, xs = np.indices((h, w), dtype=np.float32)
    acc = np.zeros((h, w), np.float32)
    k0 = -(max(1, int(taps)) // 2)
    k1 = k0 + max(1, int(taps))
    for k in range(k0, k1):
        mx = (xs + k * dx * float(smear)).astype(np.float32)
        my = (ys + k * dy * float(smear)).astype(np.float32)
        acc += cv2.remap(n, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    aniso = acc / float(k1 - k0)
    z = (aniso - float(aniso.mean())) / max(float(aniso.std()), 1e-6)
    fb = np.clip((z - float(thresh)) / max(1e-3, 2.2 - float(thresh)), 0.0, 1.0)
    if ridge > 0:                                      # 笔锋的"刷痕"再叠一层更细的纹
        fine = fbm((h, w), seed=seed + 71, octaves=3, base=60.0, gain=0.7)
        fb = np.clip(fb + ridge * np.clip((fine - 0.66) / 0.34, 0, 1), 0.0, 1.0)
    # 只在有墨处飞白；门控要**快速饱和**（alpha=0.25 即视为完全着墨）。
    # ⚠ 原先是 clip(alpha*1.6)：alpha=1 的笔画**内部**被减得最多，抗锯齿的边缘反而减得少
    #   ⇒ 细笔画被掏成"双线空心"（演示里 26 px 与 14 px 的中锋全变成两根描边）。
    #   真实笔毫是整条接触宽度一起跳开，不该挑内部下手。
    gate = np.clip(alpha * 4.0, 0.0, 1.0)
    return np.clip(1.0 - float(strength) * fb * gate, 0.0, 1.0).astype(np.float32)


# ---------------------------------------------------------------- ③ 吸


def absorb(ink: np.ndarray, seed: int = 0, grain: float = 0.22,
           mottle: float = 0.12) -> np.ndarray:
    """纸的吸水不均 → 墨色浓淡不匀。低频（浓淡块）＋高频（纤维颗粒）两层。"""
    hf = _fiber_hf(ink.shape, seed)
    lo = fbm(ink.shape, seed=seed + 13, octaves=4, base=3.5)
    k = 1.0 - float(grain) * (0.55 - hf) - float(mottle) * (0.5 - lo)
    return np.clip(ink.astype(np.float32) * k, 0.0, 1.0).astype(np.float32)


def rim_darken(ink: np.ndarray, amount: float = 0.22, radius: float = 1.6) -> np.ndarray:
    """笔画边缘积墨（湿边）：真实墨迹外缘比内部略浓，缺了它笔画像"平涂的色块"。"""
    if amount <= 0:
        return ink
    g = cv2.GaussianBlur(ink, (0, 0), max(0.6, radius))
    edge = np.clip(ink - g, 0.0, 1.0)
    return np.clip(ink + float(amount) * edge * (ink > 0.02), 0.0, 1.0).astype(np.float32)


def drip(ink: np.ndarray, seed: int = 0, count: int = 5, length=(24, 150),
         width: float = 2.4) -> np.ndarray:
    """滴痕：沿重力（屏幕 y 向下）把墨往下带，越往下越细越淡。给"墨在流"的画面用。"""
    h, w = ink.shape
    out = ink.copy()
    rng = np.random.default_rng(int(seed) + 404)
    ys, xs = np.nonzero(ink > 0.55)
    if len(ys) == 0:
        return out
    pick = rng.choice(len(ys), size=min(int(count), len(ys)), replace=False)
    for i in pick:
        y0, x0 = int(ys[i]), int(xs[i])
        L = int(rng.integers(length[0], max(length[0] + 1, length[1])))
        wdt = float(width) * float(rng.uniform(0.7, 1.4))
        for t in range(L):
            y = y0 + t
            if y >= h:
                break
            rad = max(0.6, wdt * (1.0 - 0.72 * t / max(L, 1)))
            a = max(0.0, 0.85 * (1.0 - t / max(L, 1)) ** 1.4)
            x = int(x0 + 1.6 * math.sin(t * 0.11 + i))
            if not (0 <= x < w):
                break
            cv2.circle(out, (x, y), int(round(rad)), float(a), -1, lineType=cv2.LINE_AA)
    return np.clip(out, 0.0, 1.0).astype(np.float32)


# ---------------------------------------------------------------- 合成


INK_RGB = np.asarray([0.085, 0.092, 0.115], np.float32)      # 墨不是纯黑，略偏冷
PAPER_RGB = np.asarray([1.0, 0.985, 0.955], np.float32)      # 宣纸略暖


def compose(pg: np.ndarray, ink: np.ndarray, ink_scale: float = 1.0,
            ink_rgb=INK_RGB, paper_rgb=PAPER_RGB) -> np.ndarray:
    """纸 + 墨 → BGR uint8。`ink` 是 0..1 的墨密度；墨色本身也随纸的纤维微变。"""
    p = np.clip(pg, 0, 1)[..., None] * np.asarray(paper_rgb, np.float32)[None, None, :]
    k = np.clip(ink * float(ink_scale), 0.0, 1.0)[..., None]
    ink_c = np.asarray(ink_rgb, np.float32)[None, None, :]
    out = p * (1.0 - k) + ink_c * k
    return np.clip(out * 255.0, 0, 255).astype(np.uint8)


def ink_pass(density: np.ndarray, seed: int = 0, do_bleed: bool = True,
             bleed_radius: float = 7.0, bleed_amount: float = 0.30,
             do_dry: bool = True, dry_strength: float = 0.50, dry_smear: float = 0.0,
             do_absorb: bool = True, grain: float = 0.22, mottle: float = 0.12,
             do_rim: bool = True, rim: float = 0.22, do_drip: bool = False,
             drip_count: int = 5, floor: float = 0.0, report: bool = False) -> np.ndarray:
    """把**墨密度**过一遍物理，返回最终墨密度。raw 版就是 density 本身。

    `report` 打印每一步改变了多少像素 —— 调参只能靠这个：全程盯着成品图会分不清
    "这一步没生效"和"这一步生效了但太轻"（飞白第一版就是这么漏过去的）。
    """
    a = np.clip(density.astype(np.float32), 0.0, 1.0)

    def _log(tag, before):
        if report:
            d = np.abs(a - before)
            print('    %-8s 变动>2%% 的像素 %6.2f%%   均值 %.4f→%.4f'
                  % (tag, 100 * float((d > 0.02).mean()), float(before.mean()), float(a.mean())))
        return a.copy()

    b = _log('in', a)
    if do_bleed:
        a = np.clip(a + bleed(a, radius=bleed_radius, amount=bleed_amount, seed=seed), 0, 1)
        b = _log('bleed', b)
    if do_rim:
        a = rim_darken(a, amount=rim)
        b = _log('rim', b)
    if do_dry:
        a = a * dry_brush(np.clip(a * 1.4, 0, 1), seed=seed, strength=dry_strength,
                          smear=(None if dry_smear <= 0 else dry_smear))
        b = _log('dry', b)
    if do_absorb:
        a = absorb(a, seed=seed, grain=grain, mottle=mottle)
        b = _log('absorb', b)
    if do_drip:
        a = drip(a, seed=seed, count=drip_count)
        b = _log('drip', b)
    if floor > 0:                                     # 墨色下限：纸再白也不会完全不着墨
        a = np.clip(a, 0.0, 1.0)
        a = np.where(a > 0.02, np.maximum(a, floor), a)
    return a.astype(np.float32)


# ---------------------------------------------------------------- 排版字


def render_text_mask(text: str, font_path: str, size: int, vertical: bool = False,
                     spacing: float = 1.0, margin: int = 90, pad_to=None):
    """PIL 渲染文字 → (蒙版 float32 0..1, 画布尺寸)。**字是我们自己排的**（用户明令：
    AI 伪书法不可读），所以这里只做几何，不做笔画；笔法交给 ink_pass。"""
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(font_path, int(size))
    probe = Image.new('L', (8, 8))
    d = ImageDraw.Draw(probe)
    step = int(size * float(spacing))
    if vertical:
        cw, ch = int(size * 1.25), step * len(text)
    else:
        cw, ch = step * len(text), int(size * 1.4)
    W = max(cw + 2 * margin, 64)
    H = max(ch + 2 * margin, 64)
    if pad_to:
        W, H = max(W, int(pad_to[0])), max(H, int(pad_to[1]))
    img = Image.new('L', (W, H), 0)
    dr = ImageDraw.Draw(img)
    for i, ch in enumerate(text):
        if vertical:
            box = dr.textbbox((0, 0), ch, font=font)
            ox = (W - (box[2] - box[0])) // 2 - box[0]
            oy = margin + i * step
        else:
            box = dr.textbbox((0, 0), ch, font=font)
            ox = margin + i * step
            oy = (H - (box[3] - box[1])) // 2 - box[1]
        dr.text((ox, oy), ch, fill=255, font=font)
    m = np.asarray(img, np.float32) / 255.0
    return m, (W, H)


def calli(text: str, font_path: str, size: int = 240, vertical: bool = False,
          out: str = 'calli.png', seed: int = 0, ink_scale: float = 1.0,
          raw: bool = True, pressure: float = 0.30, **kw) -> str:
    m, (W, H) = render_text_mask(text, font_path, size, vertical=vertical,
                                 spacing=kw.pop('spacing', 1.0), margin=kw.pop('margin', 90),
                                 pad_to=kw.pop('pad_to', None))
    # 排版的字是纯几何：给它一点"提按"（低频浓淡），否则每笔一样黑 —— 那是印刷
    if pressure > 0:
        pr = fbm(m.shape, seed=seed + 3, octaves=4, base=2.5)
        m = np.clip(m * (1.0 - pressure + pressure * 1.7 * pr), 0, 1)
    pg = paper(m.shape, seed=seed, tone=kw.pop('tone', 0.955))
    ink = ink_pass(m, seed=seed, **kw)
    os.makedirs(os.path.dirname(os.path.abspath(out)) or '.', exist_ok=True)
    cv2.imwrite(out, compose(pg, ink, ink_scale=ink_scale))
    if raw:
        cv2.imwrite(os.path.splitext(out)[0] + '_raw.png', compose(pg, np.clip(m, 0, 1)))
        cv2.imwrite(os.path.splitext(out)[0] + '_mask.png',
                    (np.clip(m, 0, 1) * 255).astype(np.uint8))
    print('字 %d 个  %dx%d  → %s（+ _raw/_mask）' % (len(text), W, H, out))
    return out


# ---------------------------------------------------------------- 程序墨绳


def curve_path(curve, width: float, spacing: float = 1.0) -> dict:
    """'x,y;x,y;...' → rope_texture 的走向 dict。人可以手打，也可以程序生成控制点。"""
    pts = []
    if isinstance(curve, str):
        for seg in curve.replace(' ', '').split(';'):
            if not seg:
                continue
            x, y = seg.split(',')
            pts.append((float(y), float(x)))            # 内部一律 (y, x)
    else:
        pts = [(float(y), float(x)) for (x, y) in curve]
    if len(pts) < 2:
        raise SystemExit('--curve 至少两个点，形如 "200,120;320,300;260,560"')
    n = max(2, int(len(pts) * 8))
    P = np.asarray(pts, np.float64)
    d = np.linalg.norm(np.diff(P, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(d)])
    si = np.linspace(0, s[-1], max(2, int(s[-1] / spacing) + 1))
    # 平滑插值（Catmull-Rom 近似：对坐标做三次样条）
    try:
        from scipy.interpolate import CubicSpline
        yy = CubicSpline(s, P[:, 0])(si)
        xx = CubicSpline(s, P[:, 1])(si)
    except Exception:
        yy, xx = np.interp(si, s, P[:, 0]), np.interp(si, s, P[:, 1])
    ty, tx = np.gradient(yy), np.gradient(xx)
    nrm = np.hypot(ty, tx)
    nrm[nrm == 0] = 1.0
    return {'n': int(len(si)), 'length': float(si[-1]),
            'radius_mean': float(width) / 2, 'radius_min': float(width) / 2,
            'radius_max': float(width) / 2,
            'points': np.stack([yy, xx], 1).tolist(), 's': si.tolist(),
            'radius': np.full(len(si), width / 2.0).tolist(),
            'tangent': np.stack([ty / nrm, tx / nrm], 1).tolist()}


def rope_ink(shape, path: dict, seed: int = 0, strands: int = 3, pitch: float = 3.0,
             relief: float = 1.0, light_dir=(0.7, -0.7), light_front: float = 0.5,
             pressure: float = 0.35):
    """绳子 → 墨密度。

    **绳的股纹就是笔的提按**：把 rope_texture 的圆柱明暗直接当墨的浓淡 ——
    股脊（原来画高光的地方）＝笔毫擦过留下的**飞白**，股缝＝浓墨。
    于是绞绳的螺旋自动变成了"一笔一笔写出来的"痕迹，不需要另造纹理。
    """
    import rope_texture as rt
    img, alpha, _sh = rt.render_rope(shape, path, strands=strands, pitch_factor=pitch,
                                     relief=relief, color_hi=(255, 255, 255),
                                     color_lo=(0, 0, 0), feather=1.2, ripple=0.012,
                                     light_dir=light_dir, light_front=light_front)
    lum = cv2.cvtColor(np.clip(img, 0, 255).astype(np.uint8), cv2.COLOR_BGR2GRAY)
    dens = 1.0 - lum.astype(np.float32) / 255.0          # 亮（股脊）→ 墨薄
    dens = np.clip(dens, 0.0, 1.0) * np.clip(alpha, 0.0, 1.0)
    # 沿绳的提按：起笔重、行笔中段略轻、收笔再重（"顿—提—顿"）
    if pressure > 0:
        from scipy.spatial import cKDTree
        s = np.asarray(path['s'], np.float64)
        t = np.clip(s / max(s[-1], 1e-6), 0.0, 1.0)
        # cos² 在 t=0 与 t=1 取 1、在两端之间取 0 ⇒ 两端重、中段轻
        stroke = (0.72 + 0.28 * np.cos(2.0 * math.pi * t) ** 2).astype(np.float32)
        pts = np.asarray(path['points'], np.float64)
        ys, xs = np.nonzero(dens > 0.004)            # 只有绳上的像素需要查表
        if len(ys):
            tree = cKDTree(np.stack([pts[:, 1], pts[:, 0]], 1))
            _d, ii = tree.query(np.stack([xs, ys], 1), k=1, workers=-1)
            smap = np.zeros(shape, np.float32)
            smap[ys, xs] = stroke[ii]
            dens = np.clip(dens * (1.0 - pressure + pressure * 1.25 * smap), 0.0, 1.0)
    return dens.astype(np.float32), alpha.astype(np.float32)


def rope(out: str, path: dict, size=None, seed: int = 0, raw: bool = True,
         margin: int = 120, **kw) -> str:
    """把走向画成**墨绳**并落在同一张宣纸上。（size 不给就按走向包围盒 + margin）"""
    ROPE_KEYS = ('strands', 'pitch', 'relief', 'pressure', 'light_dir', 'light_front')
    PHYS_KEYS = ('do_bleed', 'bleed_radius', 'bleed_amount', 'do_dry', 'dry_strength',
                 'dry_smear', 'do_absorb', 'grain', 'mottle', 'do_rim', 'rim',
                 'do_drip', 'drip_count', 'floor', 'report')
    rope_kw = {k: v for k, v in kw.items() if k in ROPE_KEYS}
    phys_kw = {k: v for k, v in kw.items() if k in PHYS_KEYS}
    pts = np.asarray(path['points'], np.float64)
    rr = np.asarray(path['radius'], np.float64)
    if size is None:
        y0 = int(max(0, pts[:, 0].min() - rr.max() - margin))
        y1 = int(pts[:, 0].max() + rr.max() + margin)
        x0 = int(max(0, pts[:, 1].min() - rr.max() - margin))
        x1 = int(pts[:, 1].max() + rr.max() + margin)
        p2 = dict(path)
        p2['points'] = (pts - np.array([y0, x0])).tolist()
        path, size = p2, (max(64, y1 - y0), max(64, x1 - x0))
    dens, alpha = rope_ink(size, path, seed=seed, **rope_kw)
    pg = paper(size, seed=seed)
    ink = ink_pass(dens, seed=seed, **phys_kw)
    os.makedirs(os.path.dirname(os.path.abspath(out)) or '.', exist_ok=True)
    cv2.imwrite(out, compose(pg, ink))
    if raw:
        cv2.imwrite(os.path.splitext(out)[0] + '_raw.png', compose(pg, dens))
    print('墨绳 %dx%d 覆盖 %.2f%%  → %s（+ _raw）'
          % (size[1], size[0], 100 * float((dens > 0.5).mean()), out))
    return out


# ---------------------------------------------------------------- 验收条


def strip(a: str, b: str, out: str, gap: int = 26, bg: float = 0.93) -> str:
    """把「排版的字」与「程序的墨绳」并到一张纸上 —— 判定标准只有一条：
    看不出这是两种来源。两张图都在纸上，所以并起来必须是同一张纸。"""
    ia = cv2.imread(a, cv2.IMREAD_COLOR)
    ib = cv2.imread(b, cv2.IMREAD_COLOR)
    if ia is None or ib is None:
        raise SystemExit('读不到：%s / %s' % (a, b))
    h = max(ia.shape[0], ib.shape[0])

    def fit(im):
        sc = h / im.shape[0]
        return cv2.resize(im, (max(1, int(im.shape[1] * sc)), h), interpolation=cv2.INTER_AREA)
    ia, ib = fit(ia), fit(ib)
    sep = np.full((h, int(gap), 3), int(bg * 255), np.uint8)
    cv2.imwrite(out, np.concatenate([ia, sep, ib], 1))
    print('验收条 → %s（左：排版字，右：程序墨绳）' % out)
    return out


# ---------------------------------------------------------------- CLI


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)

    c = sub.add_parser('calli', help='排版字 + 墨物理')
    c.add_argument('--text', required=True)
    c.add_argument('--font', default=r'C:\Windows\Fonts\FZSTK.TTF',
                   help='默认方正舒体（简体繁体都全，实测草书字体缺 繩/硯/縛）')
    c.add_argument('--size', type=int, default=240)
    c.add_argument('--vertical', action='store_true')
    c.add_argument('--spacing', type=float, default=1.0)
    c.add_argument('--margin', type=int, default=90)
    c.add_argument('--pressure', type=float, default=0.30)
    c.add_argument('--out', required=True)
    c.add_argument('--seed', type=int, default=0)

    r = sub.add_parser('rope', help='程序墨绳')
    r.add_argument('--curve', default='', help='"x,y;x,y;..."')
    r.add_argument('--path', default='', help='rope_texture 的 rope_path.json（可选第几条）')
    r.add_argument('--path-index', type=int, default=0)
    r.add_argument('--width', type=float, default=28.0)
    r.add_argument('--strands', type=int, default=3)
    r.add_argument('--pitch', type=float, default=3.0)
    r.add_argument('--relief', type=float, default=1.0)
    r.add_argument('--pressure', type=float, default=0.35)
    r.add_argument('--margin', type=int, default=120)
    r.add_argument('--out', required=True)
    r.add_argument('--seed', type=int, default=0)

    s = sub.add_parser('strip', help='字 vs 绳 验收条')
    s.add_argument('--a', required=True)
    s.add_argument('--b', required=True)
    s.add_argument('--out', required=True)
    s.add_argument('--gap', type=int, default=26)

    for p in (c, r):
        p.add_argument('--bleed-radius', type=float, default=7.0)
        p.add_argument('--bleed-amount', type=float, default=0.30)
        p.add_argument('--no-bleed', action='store_true')
        p.add_argument('--dry-strength', type=float, default=0.50)
        p.add_argument('--dry-smear', type=float, default=0.0,
                       help='飞白条纹的沿笔位移；0 = 按笔画宽度自动（推荐）')
        p.add_argument('--no-dry', action='store_true')
        p.add_argument('--grain', type=float, default=0.22)
        p.add_argument('--mottle', type=float, default=0.12)
        p.add_argument('--no-absorb', action='store_true')
        p.add_argument('--rim', type=float, default=0.22)
        p.add_argument('--no-rim', action='store_true')
        p.add_argument('--drip', type=int, default=0, help='滴痕条数（>0 才画）')
        p.add_argument('--floor', type=float, default=0.0)
        p.add_argument('--report', action='store_true', help='打印每一步物理改动了多少像素')

    a = ap.parse_args()
    if a.cmd == 'strip':                      # strip 没有物理参数，要在取属性之前分派
        strip(a.a, a.b, a.out, gap=a.gap)
        return 0
    phys = dict(do_bleed=not a.no_bleed, bleed_radius=a.bleed_radius,
                bleed_amount=a.bleed_amount, do_dry=not a.no_dry,
                dry_strength=a.dry_strength, dry_smear=a.dry_smear,
                do_absorb=not a.no_absorb, grain=a.grain, mottle=a.mottle,
                do_rim=not a.no_rim, rim=a.rim,
                do_drip=a.drip > 0, drip_count=max(1, a.drip), floor=a.floor,
                report=a.report)

    if a.cmd == 'calli':
        calli(a.text, a.font, size=a.size, vertical=a.vertical, out=a.out, seed=a.seed,
              spacing=a.spacing, margin=a.margin, pressure=a.pressure, **phys)
        return 0
    if a.cmd == 'rope':
        if a.path:
            import json
            info = json.load(open(a.path, encoding='utf-8'))
            path = info['paths'][min(a.path_index, len(info['paths']) - 1)]
            print('用 %s 的第 %d 条走向（长 %.0f px）' % (a.path, a.path_index, path['length']))
        else:
            path = curve_path(a.curve, a.width)
        rope(a.out, path, seed=a.seed, strands=a.strands, pitch=a.pitch, relief=a.relief,
             pressure=a.pressure, margin=a.margin, **phys)
        return 0
    return 1


if __name__ == '__main__':
    sys.exit(main())
