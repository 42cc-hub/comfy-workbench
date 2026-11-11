#!/usr/bin/env python3
"""两图差异 / 蒙版内外 / 锐度量化的「出数字」工具（2026-11-10，维护者收编）。

收编自 `agent_work/scripts/img_diff_metrics.py`（绘画作业会话原型），同时**合并**了老的
`diff_report.py`（>thresh 占比 + bbox）：一个指标口径只留一个工具，别让两份脚本各自算。

为什么固定下来：核验「局部重绘只改了蒙版内」「这一版有没有洗画质」时，一晚手写了 5 次同样的
numpy，而且每次都踩同一个坑 —— 重绘产物比输入宽/高差 1px（如 1641 → 1640），直接 `A - B`
就 broadcast 报错。本工具按较小尺寸左上角对齐并**明确打印警告**，不静默。

与邻居的分工（别混）：
  · `make_diff_mask.py`  —— 生成差异**蒙版**给重绘用
  · `img_metrics.py`（本文件） —— 出**数字指标**（MAD、>2/8/16 占比、蒙版内外、锐度）
  · `compare_sharp_pairs.py` —— 一次性的整批锐度对照（写死路径），不是通用工具

用法：
    python img_metrics.py A.png B.png
    python img_metrics.py A.png B.png --mask M.png            # 蒙版内/外分开报
    python img_metrics.py A.png B.png --mask M.png --json out.json
    python img_metrics.py A.png B.png --thresh 12,40,80 --bbox # 老 diff_report 的口径（占比+bbox）
    python img_metrics.py A.png A.png --sharp                  # 只看锐度（同图也行）
    python img_metrics.py --selftest                            # 造图自测

约定：
  · 蒙版按「R 通道 > 阈值」判定（工作台涂的是 (255,80,80)，对 R>200 敏感、对白底不敏感）
  · 蒙版外改动 >8/255 占比 >3% → 判「超出 VAE 重编码噪声」，提示检查蒙版或拼接
  · Laplacian 方差跨分辨率不可比，只在同尺寸前后比
退出码：0 正常；2 读图失败/参数问题。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
from PIL import Image

import console  # 中文控制台（GBK）里 ✓/✗ 会让脚本崩
console.setup()

MASK_THRESHOLD_DEFAULT = 200


def load_rgb(path: str) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB")).astype(np.int16)


def sharpness(a: np.ndarray) -> float:
    """Laplacian 方差：越高越锐，跨分辨率不可比。"""
    g = (0.299 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.114 * a[:, :, 2]).astype(np.float32)
    lap = (np.roll(g, 1, 0) + np.roll(g, -1, 0) + np.roll(g, 1, 1) + np.roll(g, -1, 1) - 4 * g)
    return float(lap.var())


def measure(a_path: str, b_path: str, mask_path: str | None = None,
            mask_threshold: int = MASK_THRESHOLD_DEFAULT,
            sharp: bool = False, thresholds: list[int] | None = None) -> dict:
    """算指标并返回 dict（不打印）；尺寸不一致按左上角对齐，写 size_warning。"""
    a = load_rgb(a_path)
    b = load_rgb(b_path)
    warn = ""
    if a.shape != b.shape:
        h = min(a.shape[0], b.shape[0])
        w = min(a.shape[1], b.shape[1])
        warn = f"尺寸不一致 A={a.shape[1]}x{a.shape[0]} B={b.shape[1]}x{b.shape[0]}，按 {w}x{h} 左上角对齐比较"
        a, b = a[:h, :w], b[:h, :w]

    d = np.abs(a - b)
    dmax = d.max(axis=2)
    res: dict = {
        "a": a_path, "b": b_path, "w": int(a.shape[1]), "h": int(a.shape[0]),
        "maxdiff": int(dmax.max()) if dmax.size else 0,
        "mad": round(float(d.mean()), 3),
        "changed_gt2": round(float((dmax > 2).mean() * 100), 3),
        "changed_gt8": round(float((dmax > 8).mean() * 100), 3),
        "changed_gt16": round(float((dmax > 16).mean() * 100), 3),
    }
    if warn:
        res["size_warning"] = warn

    mask = None
    maski = ""
    if mask_path:
        m = np.asarray(Image.open(mask_path).convert("RGB"))[:, :, 0]
        if m.shape != dmax.shape:
            h = min(m.shape[0], dmax.shape[0])
            w = min(m.shape[1], dmax.shape[1])
            maski = f"蒙版 {m.shape[1]}x{m.shape[0]} 与图 {dmax.shape[1]}x{dmax.shape[0]} 不一致，按 {w}x{h} 对齐"
            print(f"⚠ {maski}")
            m = m[:h, :w]
            dmm, dcc = dmax[:h, :w], d[:h, :w]
        else:
            dmm, dcc = dmax, d
        mask = m > mask_threshold
        inside_mad = float(dcc[mask].mean()) if mask.any() else 0.0
        outside_mad = float(dcc[~mask].mean()) if (~mask).any() else 0.0
        res.update({
            "mask_coverage_pct": round(float(mask.mean() * 100), 3),
            "inside_mad": round(inside_mad, 3),
            "outside_mad": round(outside_mad, 3),
            "outside_changed_gt8_pct": round(float(((dmm > 8) & (~mask)).mean() * 100), 3),
        })
        if maski:
            res["mask_size_warning"] = maski

    if sharp:
        res["lapvar_a"] = round(sharpness(a), 1)
        res["lapvar_b"] = round(sharpness(b), 1)
        if res["lapvar_a"]:
            res["lapvar_change_pct"] = round((res["lapvar_b"] / res["lapvar_a"] - 1) * 100, 2)

    for t in thresholds or []:
        tb = dmax > t
        res[f"gt_{t}"] = round(float(tb.mean() * 100), 4)
        if tb.any():
            ys, xs = np.where(tb)
            res[f"bbox_{t}"] = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
    return res


def print_report(res: dict, show_bbox: bool = False) -> None:
    for k, v in res.items():
        if k.startswith("bbox_") and not show_bbox:
            continue
        if k.endswith("_warning"):
            print(f"⚠ {k}: {v}")
            continue
        print(f"{k:<24} {v}")


def selftest() -> int:
    """造三张临时图，验：基础指标、蒙版内外、1px 尺寸差对齐、锐度。"""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        rng = np.random.default_rng(0)
        a = np.full((64, 64, 3), 10, np.uint8)
        b = a.copy()
        b[10:26, 10:26] = 250                      # 256 px 改动
        mask = np.zeros((64, 64, 3), np.uint8)
        mask[10:26, 10:26] = (255, 80, 80)         # 工作台式红蒙版
        pa, pb, pm = (os.path.join(d, n) for n in ("a.png", "b.png", "m.png"))
        Image.fromarray(a).save(pa)
        Image.fromarray(b).save(pb)
        Image.fromarray(mask).save(pm)

        res = measure(pa, pb, pm, sharp=True, thresholds=[12])
        assert res["changed_gt8"] == 6.25, res           # 256 / 4096
        assert res["mad"] == round(240 * 256 / 4096 / 1, 3), res
        assert res["mask_coverage_pct"] == 6.25, res
        assert res["inside_mad"] > 200 and res["outside_mad"] == 0, res
        assert res["outside_changed_gt8_pct"] == 0, res
        assert res["gt_12"] == 6.25 and res["bbox_12"] == [10, 10, 25, 25], res
        assert res["lapvar_a"] == 0 and res["lapvar_b"] > 0, res

        # 尺寸差 1px：裁掉右/下各 1 像素后仍能算，并带 size_warning
        pbs = os.path.join(d, "bs.png")
        Image.fromarray(b[:-1, :-1]).save(pbs)
        res2 = measure(pa, pbs)
        assert "size_warning" in res2 and (res2["w"], res2["h"]) == (63, 63), res2
        assert res2["changed_gt8"] > 0, res2

        # 噪声：给每像素随机 ±3，gt8 应仍为 0
        pn = os.path.join(d, "n.png")
        noise = np.clip(a.astype(np.int16) + rng.integers(-3, 4, a.shape), 0, 255).astype(np.uint8)
        Image.fromarray(noise).save(pn)
        res3 = measure(pa, pn)
        assert res3["changed_gt8"] == 0 and res3["changed_gt2"] > 0, res3
    print("selftest ok")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="两图差异 + 蒙版内外 + 锐度（合并原 diff_report）")
    ap.add_argument("a", nargs="?", help="图 A")
    ap.add_argument("b", nargs="?", help="图 B")
    ap.add_argument("--mask", help="蒙版图（R>阈值 视为选中）")
    ap.add_argument("--mask-threshold", type=int, default=MASK_THRESHOLD_DEFAULT,
                    help=f"蒙版阈值（默认 {MASK_THRESHOLD_DEFAULT}，按 R 通道）")
    ap.add_argument("--sharp", action="store_true", help="额外报 Laplacian 方差")
    ap.add_argument("--thresh", default="", help="额外阈值占比，逗号分隔，如 12,40,80（原 diff_report 口径）")
    ap.add_argument("--bbox", action="store_true", help="打印各阈值命中区域的 bbox")
    ap.add_argument("--json", help="把结果写成 JSON")
    ap.add_argument("--selftest", action="store_true", help="造图自测")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if not (args.a and args.b):
        ap.error("需要两张图（或用 --selftest）")

    thresholds = []
    if args.thresh:
        try:
            thresholds = [int(x) for x in args.thresh.replace(" ", "").split(",") if x]
        except ValueError:
            print(f"!! --thresh 只收逗号分隔的整数，收到：{args.thresh}", file=sys.stderr)
            return 2
    try:
        res = measure(args.a, args.b, args.mask, args.mask_threshold, args.sharp, thresholds)
    except Exception as e:
        print(f"!! 读图失败：{e}", file=sys.stderr)
        return 2

    print_report(res, show_bbox=args.bbox)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=1)

    if "outside_changed_gt8_pct" in res:
        out_pct = res["outside_changed_gt8_pct"]
        if out_pct > 3:
            print(f"\n⚠ 蒙版外仍有 {out_pct}% 像素改动 >8/255 —— 超出 VAE 重编码的正常噪声，建议检查蒙版或拼接")
        else:
            print(f"\n✓ 蒙版外改动 {out_pct}%（≤3%，属于 VAE 重新编解码噪声）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
