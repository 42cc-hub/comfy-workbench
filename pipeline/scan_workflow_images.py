#!/usr/bin/env python3
"""扫一个目录（默认递归），把**带可读 ComfyUI 工作流**的图片挑出来，可拷贝到目标目录。

用途：从缓存/归档里找回"图里带着 workflow/prompt 元数据"的成品（提示词与工作流可复用）。
判定：PNG 文本块里有 `workflow` / `prompt`（值含 `class_type` 或 `"nodes"`），或 EXIF 里含同样内容。

用法：
    python scan_workflow_images.py --dir H:\\FILE\\temple\\_PIC4 --days 14 --out G:\\ComfyUI_new\\output
    python scan_workflow_images.py --dir <D> --days 0 --list-only      # days 0 = 不限日期，只看不拷
"""
from __future__ import annotations

import argparse
import os
import shutil
import time

from PIL import Image

EXTS = ('.png', '.jpg', '.jpeg', '.webp', '.gif')
TEXT_KEYS = ('workflow', 'prompt', 'parameters', 'sd-metadata', 'comfy')


def has_workflow(path: str):
    """返回命中的元数据键列表（空列表 = 没有工作流）"""
    found = []
    try:
        im = Image.open(path)
    except Exception:
        return found
    info = dict(im.info)
    for k, v in list(info.items()):
        if not (k.lower() in TEXT_KEYS or 'workflow' in k.lower()):
            continue
        s = v.decode('utf-8', 'replace') if isinstance(v, (bytes, bytearray)) else str(v)
        if 'class_type' in s or '"nodes"' in s or 'KSampler' in s:
            found.append(k)
    ex = info.get('exif')
    if ex:
        s = ex.decode('utf-8', 'replace') if isinstance(ex, (bytes, bytearray)) else str(ex)
        if 'class_type' in s or '"nodes"' in s:
            found.append('exif')
    im.close()
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--dir', required=True, help='要扫描的目录（递归）')
    ap.add_argument('--days', type=float, default=14, help='只看最近 N 天修改过的（0 = 不限）')
    ap.add_argument('--out', default=None, help='命中文件拷到这里（不给就只打印）')
    ap.add_argument('--list-only', action='store_true', help='只列出，不拷贝（等同不给 --out）')
    a = ap.parse_args()

    cut = time.time() - a.days * 86400 if a.days and a.days > 0 else 0
    targets = []
    for r, _, fs in os.walk(a.dir):
        for f in fs:
            if f.lower().endswith(EXTS):
                p = os.path.join(r, f)
                try:
                    if os.path.getmtime(p) >= cut:
                        targets.append(p)
                except OSError:
                    pass
    targets.sort(key=lambda p: os.path.getmtime(p))
    print('扫描 %d 张（%s）' % (len(targets), '全部' if not cut else '最近 %g 天' % a.days), flush=True)

    hits, errs = [], 0
    for i, p in enumerate(targets, 1):
        ks = has_workflow(p)
        if ks:
            hits.append((p, ks))
        if i % 50 == 0:
            print('   ... %d/%d  命中 %d' % (i, len(targets), len(hits)), flush=True)
    print('命中带工作流：%d 张' % len(hits), flush=True)

    copied = 0
    for p, ks in hits:
        print('   %-52s %s' % (os.path.relpath(p, a.dir), ','.join(ks)))
        if a.out and not a.list_only:
            os.makedirs(a.out, exist_ok=True)
            name = os.path.basename(p)
            dst = os.path.join(a.out, name)
            if os.path.exists(dst):                      # 不覆盖：加 _recN 后缀
                base, ext = os.path.splitext(name)
                n = 1
                while os.path.exists(os.path.join(a.out, '%s_rec%d%s' % (base, n, ext))):
                    n += 1
                dst = os.path.join(a.out, '%s_rec%d%s' % (base, n, ext))
            shutil.copy2(p, dst)
            copied += 1
    if a.out and not a.list_only:
        print('已拷贝 %d 张到 %s' % (copied, a.out))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
