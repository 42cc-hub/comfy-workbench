#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Standalone ink/edge extraction extracted from the drawing-process pipeline.

Provenance (read-only source, not a new algorithm):
  - XDoG ink:  D:\\tem\\test_draftvid1213\\workflow\\pipeline_annot3.py, ink_mode == "xdog"
  - valley ink: D:\\tem\\test_draftvid1213\\workflow\\pipeline7.py, detect_ink()
  - valley_skel: pipeline_annot3.py, ink_mode == "valley_skel"
  - clean_ink: D:\\tem\\test_draftvid1213\\workflow\\pipeline_sem2.py, clean_ink()

No model, no training data, no weights, no GPU. Pure OpenCV (plus skimage only for
valley_skel). The tuned preset used by the pipeline is:

    XDoG: sigma=0.8, k=1.9, gamma=0.995, thr=0.85, gate=0,
          clean_width=5.0, clean_min=10

Params were tuned on ~1200 px long-side anime illustrations. They also work at
1600 px long side without rescaling; scaling sigma up (e.g. to 1.07) reduced
Canny-edge coverage in our test (95.7% -> 87.1%), so keep sigma/preblur at 0.8.
`thr` is a Lab-L difference (0..255) and does not scale.

Conventions:
  * extract_ink() returns uint8 with 255 = ink (white lines on black).
  * The CLI defaults to black lines on white because that is what the
    workbench `wb_tool edges` (and most ControlNet/LLLite maps) consumes.
  * Binary only. No grayscale response / no extra layer.
  * Input is read in BGR; the detector uses Lab L (or gray as L if a 2-D image
    is passed in). It does not resize unless --long-edge is given.

CLI examples:
    python edge_ink.py in.png out.png
    python edge_ink.py in.png out.png --mode valley --style white-on-black
    python edge_ink.py in.png out.png --mode valley_skel --dilate 1
    python edge_ink.py in.png out.png --long-edge 1600 --multiple-of 8

Import example:
    from edge_ink import extract_ink
    mask = extract_ink(bgr, mode="xdog")  # 255 = ink
"""
from __future__ import annotations

import argparse
import sys
import time

import cv2
import numpy as np


# --------------------------------------------------------------------------
# helpers copied verbatim / minimally adapted from the pipeline
# --------------------------------------------------------------------------
def _lab_l(bgr: np.ndarray) -> np.ndarray:
    """BGR uint8 -> Lab L float32. A 2-D gray image is treated as L directly."""
    if bgr.ndim == 2:
        return bgr.astype(np.float32)
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)[:, :, 0].astype(np.float32)


def clean_ink(mask: np.ndarray, max_width: float = 5.0, min_len: int = 10):
    """Drop solid blobs misread as ink, but keep their thin outline.

    Copied from pipeline_sem2.py. `mask` is >0 = ink. Returns (0/1 mask, dropped).
    """
    m = (mask > 0).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8, ltype=cv2.CV_32S)
    out = np.zeros_like(m)
    dropped = 0
    limit = max_width / 2.0
    for i in range(1, n):
        x, y, bw, bh, A = st[i]
        if A < min_len:
            dropped += 1
            continue
        sub = (lab[y:y + bh, x:x + bw] == i).astype(np.uint8)
        dt = cv2.distanceTransform(sub, cv2.DIST_L2, 3)
        thick = int((dt > limit).sum())
        if thick > 0.35 * A:
            # keep only a thin shell, do not drop the whole connected network
            out[y:y + bh, x:x + bw] |= (sub & (dt <= limit)).astype(np.uint8)
            continue
        out[y:y + bh, x:x + bw] |= sub
    return out, dropped


def valley_depth(bgr: np.ndarray, thr: float = 16.0, min_len: int = 25,
                 preblur: float = 0.8):
    """Dark-valley detector from pipeline7.detect_ink().

    For four directions and radii 2..5:
        depth = min(L(-r), L(+r)) - L(0)
    A pixel is ink when max(depth) > thr. Gradient bands are intermediate
    colours, so their depth is ~0 and they are rejected; a real dark line is
    a local luminance minimum. Returns (0/1 mask, depth float32).
    """
    L = _lab_l(bgr)
    L = cv2.GaussianBlur(L, (3, 3), preblur)
    pad = 6
    Lp = cv2.copyMakeBorder(L, pad, pad, pad, pad, cv2.BORDER_REFLECT)
    h, w = L.shape
    depth = np.full((h, w), -1e9, np.float32)
    for dx, dy in ((1, 0), (0, 1), (1, 1), (1, -1)):
        for r in (2, 3, 4, 5):
            a = Lp[pad - dy * r:pad - dy * r + h, pad - dx * r:pad - dx * r + w]
            b = Lp[pad + dy * r:pad + dy * r + h, pad + dx * r:pad + dx * r + w]
            depth = np.maximum(depth, np.minimum(a, b) - L)
    mask = (depth > thr).astype(np.uint8)
    n, cc, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    keep = np.zeros(n, np.uint8)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= min_len:
            keep[i] = 1
    return keep[cc], depth


# --------------------------------------------------------------------------
# public detectors
# --------------------------------------------------------------------------
def xdog_ink(bgr: np.ndarray, sigma: float = 0.8, k: float = 1.9,
             gamma: float = 0.995, thr: float = 0.85, preblur: float = 0.8,
             gate: float = 0.0, clean: bool = True, clean_width: float = 5.0,
             clean_min: int = 10, skeleton: bool = False):
    """XDoG ink mask (0/1). No model. `gate` = optional valley gate threshold.

    skeleton=True converts the ink mask to a 1-px centerline (the same
    skeletonize() the pipeline applies before vectorising; useful when you
    want a single-line control map instead of a 2-4 px band).
    """
    L = _lab_l(bgr)
    L = cv2.GaussianBlur(L, (3, 3), preblur)
    g1 = cv2.GaussianBlur(L, (0, 0), sigma)
    g2 = cv2.GaussianBlur(L, (0, 0), sigma * k)
    d = g1 - gamma * g2
    mask = (d < -thr).astype(np.uint8)
    if gate > 0:
        v, _ = valley_depth(bgr, thr=gate, min_len=25, preblur=preblur)
        keep = cv2.dilate(v, np.ones((3, 3), np.uint8)) > 0
        mask = ((mask > 0) & keep).astype(np.uint8)
    if clean:
        mask, _ = clean_ink(mask, max_width=clean_width, min_len=clean_min)
    if skeleton:
        from skimage.morphology import skeletonize
        mask = skeletonize(mask > 0).astype(np.uint8)
    return mask


def valley_ink(bgr: np.ndarray, thr: float = 16.0, min_len: int = 25,
               preblur: float = 0.8, skeleton: bool = False):
    """Dark-valley ink mask (0/1). skeleton=True gives a 1-px centerline."""
    mask, _ = valley_depth(bgr, thr=thr, min_len=min_len, preblur=preblur)
    if skeleton:
        from skimage.morphology import skeletonize
        mask = skeletonize(mask > 0).astype(np.uint8)
    return mask


def valley_skel_ink(bgr: np.ndarray, thr: float = 9.6,
                    canny_lo: float = 18.0, canny_hi: float = 92.0,
                    canny_blur: int = 3, gate_dilate: int = 2,
                    clean: bool = True, clean_width: float = 5.0,
                    clean_min: int = 10, preblur: float = 0.8):
    """Valley -> Canny gate -> skeletonize (single-pixel center line).

    This is the pipeline's `valley_skel` mode. The Canny gate is only a
    candidate mask; the actual line is the darkened center of the valley.
    Default thr is 16 * 0.6 = 9.6, matching the pipeline's final mask.
    """
    from skimage.morphology import skeletonize

    v = valley_ink(bgr, thr=thr, min_len=25, preblur=preblur)
    if canny_lo > 0 or canny_hi > 0:
        gray = bgr if bgr.ndim == 2 else cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        blur = int(canny_blur)
        if blur > 1 and blur % 2 == 0:
            blur += 1
        soft = cv2.GaussianBlur(gray, (blur, blur), 0) if blur > 1 else gray
        cn = cv2.Canny(soft, int(canny_lo), int(canny_hi))
        if gate_dilate > 0:
            cn = cv2.dilate(cn, np.ones((3, 3), np.uint8),
                            iterations=int(gate_dilate))
        v = ((v > 0) & (cn > 0)).astype(np.uint8)
    sk = skeletonize(v > 0).astype(np.uint8)
    if clean:
        sk, _ = clean_ink(sk, max_width=clean_width, min_len=clean_min)
    return sk


def extract_ink(bgr: np.ndarray, mode: str = "xdog", **kw) -> np.ndarray:
    """Run one detector and return uint8 255 = ink (white on black)."""
    mode = mode.lower()
    if mode == "xdog":
        m = xdog_ink(bgr, **kw)
    elif mode == "valley":
        m = valley_ink(bgr, **kw)
    elif mode == "valley_skel":
        m = valley_skel_ink(bgr, **kw)
    else:
        raise ValueError(f"unknown mode: {mode}")
    return (m > 0).astype(np.uint8) * 255


# --------------------------------------------------------------------------
# IO / CLI
# --------------------------------------------------------------------------
def _resize_long_edge(img: np.ndarray, long_edge: int = 0,
                      multiple_of: int = 0) -> np.ndarray:
    """Optional resize/snap like workbench edges(). 0/0 means untouched."""
    h, w = img.shape[:2]
    if not long_edge and not multiple_of:
        return img
    def snap(v):
        if multiple_of and multiple_of > 1:
            return max(multiple_of, int(round(float(v) / multiple_of)) * multiple_of)
        return int(v)
    if long_edge and max(w, h) != int(long_edge):
        sc = float(long_edge) / max(w, h)
        nw, nh = snap(w * sc), snap(h * sc)
    else:
        nw, nh = snap(w), snap(h)
    if (nw, nh) == (w, h):
        return img
    return cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="XDoG / valley ink extractor (no model, no GPU).")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--mode", default="xdog",
                    choices=("xdog", "valley", "valley_skel"))
    ap.add_argument("--style", default="black-on-white",
                    choices=("black-on-white", "white-on-black"),
                    help="CLI output polarity; internal mask is always 255=ink")
    ap.add_argument("--long-edge", type=int, default=0,
                    help="resize so max(w,h)=long_edge; 0 = no resize")
    ap.add_argument("--multiple-of", type=int, default=0,
                    help="snap dimensions to a multiple (e.g. 8); 0 = off")
    ap.add_argument("--dilate", type=int, default=0,
                    help="optional 3x3 dilate iterations after detection")
    ap.add_argument("--sigma", type=float, default=0.8)
    ap.add_argument("--k", type=float, default=1.9)
    ap.add_argument("--gamma", type=float, default=0.995)
    ap.add_argument("--thr", type=float, default=None,
                    help="XDoG: 0.85; valley: 16.0; valley_skel: 9.6")
    ap.add_argument("--preblur", type=float, default=0.8)
    ap.add_argument("--gate", type=float, default=0.0,
                    help="XDoG valley gate; 0 = off")
    ap.add_argument("--canny-lo", type=float, default=18.0)
    ap.add_argument("--canny-hi", type=float, default=92.0)
    ap.add_argument("--gate-dilate", type=int, default=2,
                    help="valley_skel Canny-gate dilation iterations (3x3); 2 = 5x5")
    ap.add_argument("--clean-width", type=float, default=5.0)
    ap.add_argument("--clean-min", type=int, default=10)
    ap.add_argument("--no-clean", action="store_true")
    ap.add_argument("--skeleton", action="store_true",
                    help="skeletonize the ink mask to a 1-px centerline")
    ap.add_argument("--stats", action="store_true")
    a = ap.parse_args(argv)

    t0 = time.perf_counter()
    bgr = cv2.imread(a.input, cv2.IMREAD_COLOR)
    if bgr is None:
        raise SystemExit(f"cannot read: {a.input}")
    bgr = _resize_long_edge(bgr, a.long_edge, a.multiple_of)
    if a.mode == "xdog":
        kw = dict(sigma=a.sigma, k=a.k, gamma=a.gamma,
                  thr=0.85 if a.thr is None else a.thr, preblur=a.preblur,
                  gate=a.gate, clean=not a.no_clean,
                  clean_width=a.clean_width, clean_min=a.clean_min,
                  skeleton=a.skeleton)
    elif a.mode == "valley":
        kw = dict(thr=16.0 if a.thr is None else a.thr,
                  preblur=a.preblur, skeleton=a.skeleton)
        # valley_ink has no clean parameter; keep the raw detector
    else:
        kw = dict(thr=9.6 if a.thr is None else a.thr,
                  canny_lo=a.canny_lo, canny_hi=a.canny_hi,
                  gate_dilate=a.gate_dilate, clean=not a.no_clean,
                  clean_width=a.clean_width, clean_min=a.clean_min,
                  preblur=a.preblur)
    mask = extract_ink(bgr, mode=a.mode, **kw)  # 255 = ink
    if a.dilate > 0:
        mask = cv2.dilate(mask, np.ones((2, 2), np.uint8),
                          iterations=a.dilate)
    out = (255 - mask) if a.style == "black-on-white" else mask
    cv2.imwrite(a.output, out)

    if a.stats:
        n, _ = cv2.connectedComponents((mask > 0).astype(np.uint8), 8)
        print(f"mode={a.mode} size={bgr.shape[1]}x{bgr.shape[0]} "
              f"ink_pct={100.0 * (mask > 0).mean():.3f}% "
              f"components={n - 1} sec={time.perf_counter() - t0:.2f}")
    return out


if __name__ == "__main__":
    main()
