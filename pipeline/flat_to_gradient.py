"""平涂 → 自然渐变：只改"**没有描边的色彩交界**"，有实线的地方一律不动。

为什么要有这个脚本（而不是再跑一遍 img2img）：
扩散式后处理会**随机地重画结构** —— 实测把 IL 以 denoise 0.45 压到成品上，人物和质感是变好了，
但**桌面的国际象棋棋盘开始崩坏**（格线错位、棋子融化）。这个脚本是**确定性、局部**的：
它的每一步都能指着具体像素解释，且**交界的几何位置完全不动** —— 只把硬边换成渐变。

依据用户提出的判据：
  - 相邻两个色块之间，如果**没有实线**（描边）而只是两块颜色直接相接 ⇒ 在交界处做混合渐变；
  - 如果中间有实线 ⇒ 那是"线稿"，不动（动了就毁了风格）。
反向同样成立：**渐变的梯度**可以反推出交界线 —— 本脚本第 2、3 步算的正是这个（边缘图 + 描边判定），
所以"渐变→线稿"只是把同一个核心反过来用。

流程：
  1) 中值滤波 → 颜色量化 → 连通域 ⇒ 色块标签 lab
  2) lab 的 4 邻域不一致的像素 ⇒ 交界带 edge
  3) 描边判定：交界处原图的亮度若显著低于两侧色块的均值 ⇒ 认为有实线（描边），保护
  4) 混合：对**无描边的交界**，用高斯模糊版的图取色，按距离羽化合成 ⇒ 硬边变渐变
     （可选 --global 给整幅加一点点柔和，模拟"自然渐变"；描边位置仍然保护）

用法：
  python flat_to_gradient.py in.png out.png [--band 8] [--blur 14] [--colors 32]
                                  [--line 0.82] [--global-weight 0.0] [--mask-out]
"""
import argparse
import math

import numpy as np
from PIL import Image, ImageFilter
from scipy import ndimage

import console  # 中文控制台（GBK）里 ✓/✗ 会让脚本崩
console.setup()


def _rgb_to_lum(a):
    return 0.299 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.114 * a[:, :, 2]


def flat_to_gradient(img, band=8, blur=14.0, colors=32, line_thresh=0.82,
                     global_weight=0.0, protect=2, min_region=0.003):
    """返回 (结果图, 统计 dict)。img: PIL RGB。"""
    rgb = np.asarray(img.convert("RGB")).astype(np.float32)
    h, w = rgb.shape[:2]

    # 1) 色块标签：中值滤波压掉噪点/渐变，再量化
    med = img.convert("RGB").filter(ImageFilter.MedianFilter(size=5))
    q = med.quantize(colors=colors, method=Image.MEDIANCUT, dither=Image.NONE)
    lab = np.asarray(q).astype(np.int32)

    # 1b) 合并碎色块：量化在渐变上会造出大量小色块 ⇒ 交界遍布全图（实测占比 58% ✗）。
    #     只保留大于 min_region 的"大色块"，其余像素按最近邻归给最近的大色块。
    n0 = lab.max() + 1
    sizes = ndimage.sum(np.ones_like(lab), lab, index=np.arange(n0))
    big = np.zeros(n0, bool)
    big[np.where(sizes >= min_region * lab.size)[0]] = True
    if big.sum() >= 2:
        isbig = big[lab]
        ind = ndimage.distance_transform_edt(~isbig, return_distances=False, return_indices=True)
        lab = lab[tuple(ind)]

    # 2) 交界带：4 邻域标签不一致
    edge = np.zeros((h, w), bool)
    edge[:-1, :] |= lab[:-1, :] != lab[1:, :]
    edge[1:, :] |= lab[:-1, :] != lab[1:, :]
    edge[:, :-1] |= lab[:, :-1] != lab[:, 1:]
    edge[:, 1:] |= lab[:, :-1] != lab[:, 1:]

    # 3) 描边判定：交界像素的亮度 vs 两侧色块均值
    order = np.argsort(lab.ravel())
    lum = _rgb_to_lum(rgb)
    means = ndimage.mean(lum, lab, index=np.arange(lab.max() + 1))
    ys, xs = np.where(edge)
    nb = np.zeros((h, w), np.float32)
    nb[:-1, :] = np.maximum(nb[:-1, :], np.where(lab[:-1, :] != lab[1:, :], lum[1:, :], 0))
    nb[1:, :] = np.maximum(nb[1:, :], np.where(lab[:-1, :] != lab[1:, :], lum[:-1, :], 0))
    nb[:, :-1] = np.maximum(nb[:, :-1], np.where(lab[:, :-1] != lab[:, 1:], lum[:, 1:], 0))
    nb[:, 1:] = np.maximum(nb[:, 1:], np.where(lab[:, :-1] != lab[:, 1:], lum[:, :-1], 0))
    ns = np.full((h, w), 1e9, np.float32)
    for sh, sl in ((1, slice(None)), (-1, slice(None))):
        d = np.roll(lab, sh, 0) != lab
        v = np.roll(lum, sh, 0)
        ns = np.where(d, np.minimum(ns, v), ns)
    for sh, sl in ((1, slice(None)), (-1, slice(None))):
        d = np.roll(lab, sh, 1) != lab
        v = np.roll(lum, sh, 1)
        ns = np.where(d, np.minimum(ns, v), ns)
    is_line = edge & (lum < line_thresh * np.where(ns < 1e8, ns, lum))
    line_mask = ndimage.binary_dilation(is_line, iterations=max(1, protect))

    # 4) 混合权重：交界带内靠近交界处权重高，向外羽化
    dist = ndimage.distance_transform_edt(~edge)
    band_w = np.clip(1.0 - dist / max(band, 1.0), 0.0, 1.0).astype(np.float32)
    alpha = band_w.copy()
    if global_weight > 0:
        alpha = np.maximum(alpha, global_weight)
    alpha[line_mask] = 0.0                     # 描边处 / 紧邻描边处：完全不动

    soft = np.asarray(img.convert("RGB").filter(ImageFilter.GaussianBlur(blur))).astype(np.float32)
    a3 = alpha[:, :, None]
    out = rgb * (1.0 - a3) + soft * a3
    stats = dict(colors=int(lab.max() + 1), edge_px=int(edge.sum()),
                 line_px=int(is_line.sum()),
                 blended_px=int((alpha > 0.05).sum()),
                 band_frac=float((alpha > 0.05).mean()),
                 line_frac_of_edge=float(is_line.sum() / max(edge.sum(), 1)))
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)), stats, line_mask


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--band", type=int, default=8, help="交界渐变带的宽度(px)")
    ap.add_argument("--blur", type=float, default=14.0, help="取色用的高斯半径(px)")
    ap.add_argument("--colors", type=int, default=32, help="色块量化的颜色数")
    ap.add_argument("--line", type=float, default=0.82,
                    help="描边判定阈值：交界亮度 < 该系数×两侧较暗者 ⇒ 判为实线")
    ap.add_argument("--global-weight", type=float, default=0.0,
                    help="整幅都加一点柔和的权重（0=只改交界）")
    ap.add_argument("--min-region", type=float, default=0.003,
                    help="小于该占比的色块并入最近的大色块（默认 0.3%%，防止量化噪声造出满图交界）")
    ap.add_argument("--mask-out", default=None, help="把判定为描边的像素另存一张图（自查用）")
    a = ap.parse_args()
    img = Image.open(a.src)
    out, st, lm = flat_to_gradient(img, a.band, a.blur, a.colors, a.line, a.global_weight,
                                   min_region=a.min_region)
    out.save(a.dst)
    if a.mask_out:
        Image.fromarray((lm * 255).astype(np.uint8)).save(a.mask_out)
    print("%s -> %s  色块 %d  交界 %d px（判为描边 %d px，占交界 %.0f%%）  混合区 %.1f%%"
          % (a.src.split("\\")[-1], a.dst.split("\\")[-1], st["colors"], st["edge_px"],
             st["line_px"], 100 * st["line_frac_of_edge"], 100 * st["band_frac"]))


if __name__ == "__main__":
    main()
