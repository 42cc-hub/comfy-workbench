"""碎镜滤镜：按脆性断裂的物理规律生成裂纹网，把每块碎片当**镜面**做 3D 偏转＋旋转。

裂纹网的物理依据（决定 crack_mask 里每个参数为什么长这样）：
- 玻璃是脆性非晶固体，无塑性变形 ⇒ 裂纹是**直的 ＋ 小尺度抖动**。
- 冲击先出赫兹锥形裂纹，随后背面拉应力出**径向裂纹**（蛛网辐条），
  再出**同心裂纹**（弯曲波反射造成的环向应力）⇒ 形貌 = 原点 + N 条辐条 + M 条同心弧。
- 裂纹速度超过约 0.4–0.5 倍瑞利波速时发生微分支不稳定 ⇒ 辐条按概率分叉（±20–40°），自相似。
- **二级裂纹**：应力重分配会在"大块"里再生裂纹把它切开（碎块尺度幂律的来源）。

碎片渲染（每条都是踩过坑后的定论）：
- **碎片是主体，裂纹只是"它们没挨上"的地方**：先做完整划分（裂纹像素按最近邻归给相邻块，
  像 Voronoi 一样铺满全图），再让每块**按固定像素边距内缩**。不要「独立裂纹带 + 按比例缩小」
  两套叠加 —— 那会让缝变成 20+ px 的宽黑带，而亮沿还悬在带子中间。
- 边距用**像素**而非比例：压碎区宽度本来就近常数。**断面亮沿属于每块自己的贴图**，跟着块动。
- **每块的旋转用"步进试转"定界**（用户提出的算法）：按顺序逐块处理，
  以 step_angle 向正负两侧逐步试转，直到与已提交的块重叠 ⇒ 得到上下界，
  再夹到 max_angle，然后在界内随机取一个角度提交。
  好处：小块因为力臂短能转得多，大块被自己的角点限制住 —— 自动产生大小不等的旋转，
  而且**不重叠是测出来的**，不靠解析余量（解析余量算不准：细长块短边方向的余量
  小于按等效半径算的值，实测漏过 266–1396 px 重叠）。

用法：
    python shatter_glass.py in.png out.png [--origin 0.45,0.32] [--splits 20] [--seed 7]
"""
import argparse
import math
import os

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage


# ---------- 裂纹网 ----------

def _wobble(rng, n, amp):
    """横向抖动：累积随机步 + 细尺度噪声 ⇒ 自相似（分形）偏折，对应裂纹"直但不僵"。"""
    walk = np.cumsum(rng.normal(0, 1, n))
    fine = rng.normal(0, 0.35, n)
    w = walk / (np.abs(walk).max() + 1e-9) + fine
    return w * amp


def _ray(rng, p0, ang, r_max, amp, branch_p, depth, pts):
    n = 60
    rs = np.linspace(0, r_max, n)
    lat = _wobble(rng, n, amp * (rs / max(r_max, 1)) ** 1.4 * 10.0)
    xs = p0[0] + np.cos(ang) * rs - np.sin(ang) * lat
    ys = p0[1] + np.sin(ang) * rs + np.cos(ang) * lat
    pts.append(list(zip(xs.tolist(), ys.tolist())))
    if depth > 0 and rng.random() < branch_p:
        k = int(rng.integers(int(n * 0.25), int(n * 0.8)))
        d_ang = (1 if rng.random() < 0.5 else -1) * math.radians(rng.uniform(20, 40))
        _ray(rng, (xs[k], ys[k]), ang + d_ang, r_max * rng.uniform(0.35, 0.75),
             amp * 0.7, branch_p * 0.6, depth - 1, pts)


def _arc(rng, p0, r, a0, a1, wob, pts):
    n = max(30, int(abs(a1 - a0) * r / 4))
    angs = np.linspace(a0, a1, n)
    rr = r + _wobble(rng, n, wob)
    pts.append(list(zip((p0[0] + np.cos(angs) * rr).tolist(),
                        (p0[1] + np.sin(angs) * rr).tolist())))


def crack_mask(size, origin=None, n_rays=10, arc_ratio=1.7, n_arcs=6,
               branch_p=0.6, depth=2, width=3, seed=0,
               n_splits=20, min_shard=800, first_arc=0.20):
    """生成裂纹网并做**完整划分**：返回 (crack, labels, n, origin)。
    labels 铺满全图（裂纹像素按最近邻归给相邻块），碎片之间没有"独立的黑带"。"""
    rng = np.random.default_rng(seed)
    W, H = size
    p0 = origin if origin is not None else (0.45 * W, 0.32 * H)
    r_max = math.hypot(W, H)

    pts = []
    base = rng.uniform(0, 2 * math.pi)
    for i in range(n_rays):
        ang = base + 2 * math.pi * i / n_rays + rng.normal(0, 0.06)
        _ray(rng, p0, ang, r_max, 1.0, branch_p, depth, pts)
    r = min(W, H) * first_arc
    for _ in range(n_arcs):
        if r > r_max:
            break
        if rng.random() < 0.55:
            _arc(rng, p0, r, 0, 2 * math.pi, r * 0.022, pts)
        else:
            a = rng.uniform(0, 2 * math.pi)
            for _seg in range(2):
                span = 0.30 * 2 * math.pi
                _arc(rng, p0, r, a, a + span, r * 0.022, pts)
                a += span + rng.uniform(0.15, 0.5)
        r *= arc_ratio * rng.uniform(0.92, 1.08)

    m = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(m)
    for poly in pts:
        d.line(poly, fill=255, width=width, joint="curve")
    crack = np.array(m) > 0

    sl = np.ones((3, 3), bool)

    def _relabel():
        return ndimage.label(~crack, structure=sl)

    def _merge_slivers(lab, ck):
        n = lab.max()
        if n == 0:
            return ck
        sizes = ndimage.sum(np.ones_like(lab), lab, range(1, n + 1))
        small = np.where(sizes < min_shard)[0] + 1
        if small.size:
            ck = ck | np.isin(lab, small.tolist())
        return ck

    labels, n = _relabel()
    crack = _merge_slivers(labels, crack)
    for _ in range(n_splits):
        labels, n = _relabel()
        if n == 0:
            break
        sizes = ndimage.sum(np.ones_like(labels), labels, range(1, n + 1))
        idx = int(np.argmax(sizes)) + 1
        if sizes[idx - 1] < 2 * min_shard:
            break
        ys, xs = np.where(labels == idx)
        P = np.stack([xs, ys], 1).astype(np.float32)
        c = P.mean(0)
        th = rng.uniform(0, math.pi)
        u = np.array([math.cos(th), math.sin(th)], np.float32)
        half = float(np.abs((P - c) @ u).max()) + width * 2
        cc = c + u * (rng.uniform(-0.40, 0.40) * half)   # 偏心切割 ⇒ 大小不均
        tmp = Image.new("L", (W, H), 0)
        ImageDraw.Draw(tmp).line(
            [tuple((cc - u * half).tolist()), tuple((cc + u * half).tolist())],
            fill=255, width=width)
        crack = crack | ((np.array(tmp) > 0) & (labels == idx))
        labels, n = _relabel()
        crack = _merge_slivers(labels, crack)

    labels, n = _relabel()
    ind = ndimage.distance_transform_edt(crack, return_distances=False, return_indices=True)
    labels = labels[tuple(ind)]
    return crack, labels, n, p0


# ---------- 镜面渲染 ----------

def fill_partition(crack):
    """把裂纹像素按最近邻归给相邻块 ⇒ 铺满全图的完整划分（不合并小块，尊重手画设计）。"""
    labels, n = ndimage.label(~crack, structure=np.ones((3, 3), bool))
    if n == 0:
        return labels, 0
    ind = ndimage.distance_transform_edt(crack, return_distances=False, return_indices=True)
    return labels[tuple(ind)], n


def sample_angle(rng, bneg, bpos, bias=0.35, n=401):
    """在 [-bneg, bpos] 内取角，**偏向两端**：两个正态分别以 +bpos 与 -bneg 为中心，
    σ = 该端到 0 的距离 × bias，叠加后按范围截断、归一化。
    bias=0 时退化为"只在两端取"；bias 很大时接近均匀。"""
    if bpos <= 0 and bneg <= 0:
        return 0.0
    grid = np.linspace(-bneg, bpos, n)
    p = np.zeros(n)
    if bpos > 0:
        s = max(bpos * bias, 1e-6)
        p += np.exp(-0.5 * ((grid - bpos) / s) ** 2)
    if bneg > 0:
        s = max(bneg * bias, 1e-6)
        p += np.exp(-0.5 * ((grid + bneg) / s) ** 2)
    if p.sum() <= 0:
        return float(rng.uniform(-bneg, bpos))
    p /= p.sum()
    return float(rng.choice(grid, p=p))


def shatter(img, origin=None, seed=0, margin=4, shrink=1.0, max_angle=10.0,
            step_angle=0.25, angle_bias=0.35, contract=0, contract_step=2,
            tilt=1.0, parallax=18.0, light=(-0.55, -0.62),
            light_gain=0.22, n_rays=10, n_arcs=6, width=3, n_splits=20,
            min_shard=800, first_arc=0.20, edge=150.0,
            crack_from=None, crack_thresh=24):
    """每块按"步进试转"确定可用旋转范围，在范围内随机取角后提交（不重叠由测试保证）。"""
    rng = np.random.default_rng(seed + 991)
    W, H = img.size
    src = img.convert("RGB")
    if crack_from:
        # 手工分割线：与内容原图逐像素比对，取"被改动的像素"当裂纹 ——
        # 这样人画在图上也不会污染画面（内容仍从原图取）。
        other = np.asarray(Image.open(crack_from).convert("RGB")).astype(np.int16)
        base = np.asarray(src).astype(np.int16)
        if other.shape != base.shape:
            raise SystemExit("手工分割线文件与原图尺寸不同：%s vs %s" % (other.shape, base.shape))
        crack = np.abs(other - base).max(axis=2) > crack_thresh
        # 不做形态学：闭运算会把两条裂纹之间很窄的小块填掉（实测块数 57→38、留下一个 46% 的巨块）
        labels, n = fill_partition(crack)
    else:
        _, labels, n, p0 = crack_mask((W, H), origin, n_rays=n_rays, n_arcs=n_arcs,
                                      width=width, seed=seed, n_splits=n_splits,
                                      min_shard=min_shard, first_arc=first_arc)

    out = np.zeros((H, W, 3), np.float32)
    taken = np.zeros((H, W), bool)                 # 已提交的像素
    lx, ly = light
    nl = math.hypot(lx, ly) + 1e-9
    lx, ly = lx / nl, ly / nl

    sizes_all = ndimage.sum(np.ones_like(labels), labels, range(1, labels.max() + 1))
    order = np.argsort(sizes_all)[::-1] + 1        # 先大块后小块
    objs = ndimage.find_objects(labels)
    nsteps = max(1, int(round(max_angle / step_angle)))
    clipped = 0
    fallback = 0
    angles = []
    placements = []          # [mask(局部), content(局部), 画布左上角 x, y]

    for i in order:
        if i - 1 >= len(objs):
            continue
        sl = objs[i - 1]
        if sl is None:
            continue
        sy0, sy1, sx0, sx1 = sl[0].start, sl[0].stop, sl[1].start, sl[1].stop
        sub = (labels[sy0:sy1, sx0:sx1] == i)
        if sub.sum() < 4 * margin:
            continue
        sm = ndimage.binary_erosion(sub, iterations=margin)   # 固定像素内缩
        if shrink < 1.0:
            # 再按比例缩：绕几何中心缩到 shrink（等效半径 × (1-shrink) 的额外侵蚀）。
            # 这一步直接决定**转动空间**——缩得越多，允许的转角越大、缝也越宽。
            r_eq = math.sqrt(sub.sum() / math.pi)
            extra = int(round((1.0 - shrink) * r_eq))
            if extra > 0:
                sm = ndimage.binary_erosion(sm, iterations=extra)
        if sm.sum() < 4:
            continue
        ys2, xs2 = np.where(sm)
        cy, cx = float(ys2.mean()), float(xs2.mean())
        arm = max(float(np.hypot(ys2 - cy, xs2 - cx).max()), 1.0)

        # patch 要留足 padding，否则块转到一半会被自己的 patch 边界裁掉
        pad = int(math.ceil(arm * math.sin(math.radians(max_angle)) + margin + 4))
        py0, py1 = max(0, sy0 - pad), min(H, sy1 + pad)
        px0, px1 = max(0, sx0 - pad), min(W, sx1 + pad)
        pw, ph = px1 - px0, py1 - py0
        pm0 = np.zeros((ph, pw), bool)
        pm0[sy0 - py0:sy1 - py0, sx0 - px0:sx1 - px0] = sm
        cxp, cyp = cx + (sx0 - px0), cy + (sy0 - py0)          # patch 坐标下的形心

        # 本块的"领地"：未内缩的那块区域。块与块的领地互斥，所以只要限制
        # **别转出自己的领地**，重叠在几何上就不可能发生（比"只测已提交的像素"更严：
        # 只测已提交像素时，先处理的块旋转后会占用后处理块的领地，后者在原位就已经撞上）。
        cell = np.zeros((ph, pw), bool)
        cell[sy0 - py0:sy1 - py0, sx0 - px0:sx1 - px0] = (labels[sl] == i)

        # 内容：按偏转角视差采样（镜面倾向哪边就看到哪边）
        nx, ny = rng.normal(0, tilt), rng.normal(0, tilt)
        ox, oy = int(round(nx * parallax)), int(round(ny * parallax))
        cont = Image.new("RGB", (pw, ph), (0, 0, 0))
        cx0, cy0 = max(0, -ox), max(0, -oy)
        cx1, cy1 = min(pw, W - px0 - ox), min(ph, H - py0 - oy)
        if cx1 > cx0 and cy1 > cy0:
            cont.paste(src.crop((px0 + cx0 + ox, py0 + cy0 + oy,
                                 px0 + cx1 + ox, py0 + cy1 + oy)), (cx0, cy0))
        cont_a = np.asarray(cont).astype(np.float32)
        b = 1.0 + light_gain * (nx * lx + ny * ly)
        cont_a = np.clip(cont_a * b, 0, 255)

        pm_img = Image.fromarray((pm0 * 255).astype(np.uint8))
        base_slice = (slice(py0, py1), slice(px0, px1))

        def placement(angle):
            """返回 (全局遮罩切片, 该切片在画布中的位置)。只转遮罩（NEAREST，快）。"""
            pm = pm_img.rotate(angle, resample=Image.NEAREST,
                               center=(cxp, cyp)) if abs(angle) > 1e-6 else pm_img
            m = np.asarray(pm) > 127
            return m

        def hit(angle):
            m = placement(angle)
            return bool((m & ~cell).any())      # 转出领地就算越界

        # 步进试转找上下界（与已提交的块比较）
        bpos = 0.0
        for k in range(1, nsteps + 1):
            if hit(k * step_angle):
                break
            bpos = k * step_angle
        bneg = 0.0
        for k in range(1, nsteps + 1):
            if hit(-k * step_angle):
                break
            bneg = k * step_angle
        bpos = min(max_angle, bpos)
        bneg = min(max_angle, bneg)
        if bpos <= 0 and bneg <= 0:
            ang = 0.0
        else:
            ang = sample_angle(rng, bneg, bpos, angle_bias)
        m = placement(ang)
        # 只在 step 的整数倍上测过，采样角落在两步之间仍可能越界 ⇒ 越界就回退到
        # 已实测通过的最大角度（回退次数报出来，用来判断"界"找得准不准）
        if (m & ~cell).any():
            fallback += 1
            ok = 0.0
            kmax = int(math.floor(abs(ang) / step_angle))
            for k in range(1, kmax + 1):
                a = math.copysign(k * step_angle, ang)
                if (placement(a) & ~cell).any():
                    break
                ok = a
            ang = ok
            m = placement(ang)

        if not m.any():
            continue
        angles.append(abs(ang))
        content = (cont_a if abs(ang) < 1e-6 else
                   np.asarray(cont.rotate(ang, resample=Image.BICUBIC,
                                          center=(cxp, cyp))).astype(np.float32))
        # 断面亮沿：这一块自己的内边界（属于贴图，跟着块一起转）
        inner = m & ~ndimage.binary_erosion(m, iterations=1)
        content = content.copy()
        content[inner] = np.clip(content[inner] + edge, 0, 255)

        tgt = taken[base_slice]
        here = int((m & tgt).sum())
        clipped += here
        if os.environ.get("SHATTER_DEBUG") and here > 200:
            print("  DBG piece=%d area=%d ang=%.3f bpos=%.2f bneg=%.2f clip=%d hit(ang)=%s"
                  % (i, int(sm.sum()), ang, bpos, bneg, here, hit(ang)))
        m = m & ~tgt
        if not m.any():
            continue
        placements.append([m, content, px0, py0])

    # ---- 收缩（向画面中心塌陷）：按块心到中心的距离**升序**逐块向中心步进移动，
    #      撞到别的块就停；这是一次收缩。重复多轮直到没有块能再动（稳态）——
    #      迭代的意义在于：先移动的块会挡住后移动的块，后者的让位又反过来给前者腾出空间。
    #      效果是把黑缝往**外层**挤，画面内部的缝变少。
    if contract > 0 and placements:
        owner = np.zeros((H, W), np.int32)
        cents = []
        for idx, (m, content, tx, ty) in enumerate(placements):
            owner[ty:ty + m.shape[0], tx:tx + m.shape[1]][m] = idx + 1
            ys_, xs_ = np.where(m)
            cents.append([tx + float(xs_.mean()), ty + float(ys_.mean())])
        ctr = (W / 2.0, H / 2.0)
        order2 = sorted(range(len(placements)),
                        key=lambda k: math.hypot(cents[k][0] - ctr[0], cents[k][1] - ctr[1]))
        slid = 0
        for _it in range(contract):
            progress = 0.0
            for idx in order2:
                m, content, tx, ty = placements[idx]
                for _s in range(400):            # 该块一直走到走不动为止
                    vx, vy = ctr[0] - cents[idx][0], ctr[1] - cents[idx][1]
                    d = math.hypot(vx, vy)
                    if d < 1.0:
                        break
                    ux, uy = vx / d, vy / d
                    moved_here = False
                    # 多方向采样：以"朝中心"为中心，依次偏转（含 ±90° 即垂直于它）。
                    # 顶住时块会**平行于挡它的那块滑动**，而不是就此停住 —— 这是关键：
                    # 只试一个方向时，正对着挡住的块就再也动不了，黑缝挤不出去。
                    for deg in (0, 15, -15, 30, -30, 45, -45, 60, -60, 75, -75, 90, -90):
                        th = math.radians(deg)
                        dx_, dy_ = ux * math.cos(th) - uy * math.sin(th), \
                                   ux * math.sin(th) + uy * math.cos(th)
                        step = min(float(contract_step), d)
                        ntx = tx + int(round(dx_ * step))
                        nty = ty + int(round(dy_ * step))
                        if ntx == tx and nty == ty:
                            continue
                        if ntx < 0 or nty < 0 or ntx + m.shape[1] > W or nty + m.shape[0] > H:
                            continue
                        so = owner[nty:nty + m.shape[0], ntx:ntx + m.shape[1]]
                        if (m & (so > 0) & (so != idx + 1)).any():
                            continue
                        owner[ty:ty + m.shape[0], tx:tx + m.shape[1]][m] = 0
                        tx, ty = ntx, nty
                        owner[ty:ty + m.shape[0], tx:tx + m.shape[1]][m] = idx + 1
                        placements[idx] = [m, content, tx, ty]
                        cents[idx] = [cents[idx][0] + dx_ * step, cents[idx][1] + dy_ * step]
                        if deg != 0:
                            slid += 1
                        progress += max(0.0, d - math.hypot(ctr[0] - cents[idx][0],
                                                            ctr[1] - cents[idx][1]))
                        moved_here = True
                        break
                    if not moved_here:
                        break
            # 只有"净向内的进展"才算动过；纯滑动不推进就说明到稳态了
            if progress < 1.0:
                break

    # 注：曾试做「长大/膨胀」这一步（把黑缝吃掉）—— 它与收缩是同一台机器、方向相反，
    # 但**同样需要滑动**才动得起来；因为「胀不动就滑一格再胀」的分支没写完，先撤掉，
    # 不留在工具里当坏分支。要做时按收缩那套（13 方向扇 + 迭代到稳态）补即可。

    # ---- 合成
    for (m, content, tx, ty) in placements:
        sl = (slice(ty, ty + m.shape[0]), slice(tx, tx + m.shape[1]))
        tgt = taken[sl]
        free = m & ~tgt
        if free.any():
            dst = out[sl]
            dst[free] = content[free]
            tgt |= free

    # 黑缝的空间分布：均值半径 / 最大半径（1.0 = 全挤在外圈）。收缩是否生效看这个数。
    yy, xx = np.mgrid[0:H, 0:W]
    rad = np.hypot(xx - W / 2.0, yy - H / 2.0) / (0.5 * math.hypot(W, H))
    gapmask = ~taken
    gap_r = float(rad[gapmask].mean()) if gapmask.any() else 0.0

    return (Image.fromarray(out.astype(np.uint8)), labels, n,
            clipped, float(gapmask.mean()), fallback,
            (float(np.mean(angles)) if angles else 0.0,
             float(np.max(angles)) if angles else 0.0), gap_r, slid)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--origin", default=None, help="冲击点，相对坐标 0.45,0.32")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--rays", type=int, default=10)
    ap.add_argument("--arcs", type=int, default=6)
    ap.add_argument("--first-arc", type=float, default=0.20, help="第一条同心弧半径(相对短边)")
    ap.add_argument("--splits", type=int, default=20, help="二级裂纹次数（越少块越大）")
    ap.add_argument("--min-shard", type=int, default=800)
    ap.add_argument("--margin", type=int, default=4, help="每块内缩像素 ⇒ 缝宽≈2×margin")
    ap.add_argument("--shrink", type=float, default=1.0,
                    help="再按比例绕几何中心缩小（如 0.9）；缩得越多转动空间越大、缝越宽")
    ap.add_argument("--max-angle", type=float, default=10.0, help="每块旋转上限(度)")
    ap.add_argument("--step-angle", type=float, default=0.25, help="试转步长(度)")
    ap.add_argument("--angle-bias", type=float, default=0.35,
                    help="转角采样偏向两端的程度（双正态 σ=界×该系数，叠加后截断归一化）")
    ap.add_argument("--contract", type=int, default=12,
                    help="向画面中心收缩的轮数（0=关闭）；重复到没有块能动即为稳态")
    ap.add_argument("--contract-step", type=int, default=2, help="收缩时每次向中心移动的像素")
    ap.add_argument("--tilt", type=float, default=1.0)
    ap.add_argument("--parallax", type=float, default=18.0)
    ap.add_argument("--light-gain", type=float, default=0.22)
    ap.add_argument("--edge", type=float, default=150.0)
    ap.add_argument("--width", type=int, default=3, help="裂纹线宽（只影响划分，不画出来）")
    ap.add_argument("--crack-from", default=None,
                    help="手工分割线：一张在原图上画了线的图；与输入原图比对，取被改动的像素当裂纹")
    ap.add_argument("--crack-thresh", type=int, default=24, help="判定被改动的像素差阈值")
    args = ap.parse_args()

    img = Image.open(args.src)
    origin = None
    if args.origin:
        fx, fy = (float(v) for v in args.origin.split(","))
        origin = (fx * img.width, fy * img.height)
    out, labels, n, clipped, gap, fallback, (ang_mean, ang_max), gap_r, slid = shatter(
        img, origin=origin, seed=args.seed, margin=args.margin, shrink=args.shrink,
        max_angle=args.max_angle, step_angle=args.step_angle, tilt=args.tilt,
        angle_bias=args.angle_bias, contract=args.contract,
        contract_step=args.contract_step,
        parallax=args.parallax, light_gain=args.light_gain, n_rays=args.rays,
        n_arcs=args.arcs, width=args.width, n_splits=args.splits,
        min_shard=args.min_shard, first_arc=args.first_arc, edge=args.edge,
        crack_from=args.crack_from, crack_thresh=args.crack_thresh)
    out.save(args.dst)
    sizes = ndimage.sum(np.ones_like(labels), labels, range(1, n + 1))
    sizes = sizes[sizes > 0]
    print("%s -> %s  碎块 %d  最大 %.1f%%  中位 %d px  缝占比 %.1f%%  缝半径 %.3f  让位 %d  "
          "回退 %d  转角 均值%.2f° 最大%.2f°  滑动步 %d"
          % (os.path.basename(args.src), os.path.basename(args.dst), n,
             100 * sizes.max() / (img.width * img.height), int(np.median(sizes)),
             100 * gap, gap_r, clipped, fallback, ang_mean, ang_max, slid))


if __name__ == "__main__":
    main()
