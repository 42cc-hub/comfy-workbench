#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""交付图转 JPEG —— 投稿前最后一道工序（见 README §⑦-c）。

为什么：pixiv 单张上限 32MB，但**链路不稳时真正卡人的是体积**。同一批 2000 宽的
PNG 常是 5~7MB/张（高细节图 1.1~1.6 bytes/px），转 JPEG q95 后约 1/4，
而 pixiv 服务器端本来就把 PNG 重新编码成 JPEG，所以这一步几乎不损失。

用法：
  python to_jpeg.py <task_dir>                 # 改 uploads_img/ 与 uploads_job/*/job.json
  python to_jpeg.py <task_dir> --dry-run       # 只报数，不动文件
  python to_jpeg.py <task_dir> --quality 92

做的事：
  1. uploads_img/*.png → *.jpg（q95, 4:4:4, optimize）
  2. 原 PNG 移到 uploads_img_png_src/（不删，可退回）
  3. job.json 的 files[].name/filename 改 .jpg，并补 files[].type = image/jpeg
     —— 油猴脚本 `new File(..., {type: f.type || 'image/png'})`：不补这个字段，
     JPEG 字节会被贴成 image/png，pixiv 可能直接拒收。
  4. status.json 里 groups[].images 同步成新文件名（保持 indent=2 / ensure_ascii=False）
"""
import argparse
import glob
import io
import json
import os
import shutil
import sys

from PIL import Image


def load(p):
    # utf-8-sig：手写/PS 5.1 存的 json 带 BOM（坑 11/23），光 utf-8 会直接抛
    with io.open(p, encoding="utf-8-sig") as fh:
        return json.load(fh)


def dump(p, obj):
    with io.open(p, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task_dir")
    ap.add_argument("--quality", type=int, default=95)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--img-sub", default="uploads_img")
    ap.add_argument("--bak-sub", default="uploads_img_png_src")
    ap.add_argument("--out-sub", default="",
                    help="JPEG 写到这个子目录（默认与 --img-sub 相同）；非空且不同时 PNG 原地不动，"
                         "适合「放大产物放 art/、只把 JPEG 交进 uploads_img/」")
    a = ap.parse_args()

    root = os.path.abspath(a.task_dir)
    src = os.path.join(root, a.img_sub)
    bak = os.path.join(root, a.bak_sub)
    dst_dir = os.path.join(root, a.out_sub) if a.out_sub else src
    move_png = os.path.abspath(dst_dir) == os.path.abspath(src)
    if not os.path.isdir(src):
        sys.exit("no such dir: %s" % src)
    os.makedirs(dst_dir, exist_ok=True)

    pngs = sorted(f for f in os.listdir(src) if f.lower().endswith(".png"))
    if not pngs:
        print("nothing to do: %s 里没有 .png" % src)
        return

    total_in = total_out = 0
    renamed = {}                      # stem -> new filename
    for f in pngs:
        p = os.path.join(src, f)
        stem = os.path.splitext(f)[0]
        out = os.path.join(dst_dir, stem + ".jpg")
        n_in = os.path.getsize(p)
        if a.dry_run:
            im = Image.open(p)
            b = io.BytesIO()
            im.convert("RGB").save(b, "JPEG", quality=a.quality, subsampling=0, optimize=True)
            n_out = b.tell()
        else:
            im = Image.open(p).convert("RGB")
            im.save(out, "JPEG", quality=a.quality, subsampling=0, optimize=True)
            n_out = os.path.getsize(out)
            if move_png:
                os.makedirs(bak, exist_ok=True)
                shutil.move(p, os.path.join(bak, f))
        total_in += n_in
        total_out += n_out
        renamed[f] = os.path.basename(out)
        print("  %-42s %5.2fMB -> %5.2fMB  %s" % (
            f, n_in / 1048576.0, n_out / 1048576.0, "" if not a.dry_run else "(dry)"))

    print("%d 张：%.2fMB -> %.2fMB（-%.0f%%）" % (
        len(pngs), total_in / 1048576.0, total_out / 1048576.0,
        100.0 * (1 - float(total_out) / total_in) if total_in else 0))

    # ---- job.json / status.json ----
    tasks = sorted(glob.glob(os.path.join(root, "uploads_job", "*", "job.json")))
    for jp in tasks:
        job = load(jp)
        hit = 0
        for ent in job.get("files", []):
            for k in ("name", "filename"):
                old = os.path.basename(ent.get(k) or "")
                if old in renamed:
                    ent[k] = renamed[old]
                    hit += 1
            if os.path.splitext(os.path.basename(ent.get("filename") or ""))[1].lower() in (".jpg", ".jpeg"):
                ent["type"] = "image/jpeg"
            elif ent.get("type") == "image/jpeg":
                ent.pop("type")
        if hit:
            print("job  %s  (%d 项改名)" % (os.path.relpath(jp, root), hit))
            if not a.dry_run:
                dump(jp, job)

    sp = os.path.join(root, "status.json")
    if os.path.isfile(sp):
        st = load(sp)
        hit = 0
        for g in st.get("groups", []) or []:
            g["images"] = [renamed.get(os.path.basename(x), x) for x in (g.get("images") or [])]
            hit += 1 if g.get("images") else 0
        if hit:
            print("status.json  %d 组 images 同步" % hit)
            if not a.dry_run:
                dump(sp, st)

    if a.dry_run:
        print("(dry-run：没有动任何文件)")


if __name__ == "__main__":
    main()
