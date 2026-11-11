#!/usr/bin/env python3
"""找出"experiments 里哪些文件**已经逐字节存在于 task/**"（即已备份，可删）。

用途：用户说"已经备份到 task 目录下的也可以删除"。这句话有两种读法，先把事实算清楚：
  · 读法 A（逐文件）：experiments 里某个文件与 task 里的某个文件**内容完全相同**；
  · 读法 B（按作品）：某个 experiment 目录对应的作品已经发布/打包进 task（例如
    `experiments/ink_wash` ↔ `task/ink20260928`），但两者的内容是**不同的**（工作目录 ≠ 成品包），
    删它等于删掉中间过程与人工作品。

本脚本只算读法 A（可验证、可安全删），并把读法 B 的候选与其中的人工作品列出来供人判断。
用法：python find_backups.py [--root DIR] [--minsize 100000]
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import os

import console  # 中文控制台（GBK）里 ✓/✗ 会让脚本崩
console.setup()

ROOT_DEFAULT = r'G:\ComfyUI_new\agent_work\pixiv_publishing'
HUMAN_HINT = ('\\ps\\', 'canvas', 'annotation', '_ps.', 'layer_l', 'mask_user')


def sha(p: str, buf: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(buf), b''):
            h.update(b)
    return h.hexdigest()


def index(root: str, minsize: int):
    d = collections.defaultdict(list)
    for r, ds, fs in os.walk(root):
        ds[:] = [x for x in ds if x != '__pycache__']
        for f in fs:
            p = os.path.join(r, f)
            try:
                if os.path.getsize(p) < minsize:
                    continue
                d[sha(p)].append(p)
            except OSError:
                pass
    return d


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', default=ROOT_DEFAULT)
    ap.add_argument('--minsize', type=int, default=100000)
    ap.add_argument('--delete', action='store_true',
                    help='删除 experiments 侧的副本（内容已在 task 中保留），删后复核 task 侧仍在')
    a = ap.parse_args()
    exp = os.path.join(a.root, 'experiments')
    task = os.path.join(a.root, 'task')
    print('哈希扫描（>%.0f KB）…' % (a.minsize / 1000))
    E, T = index(exp, a.minsize), index(task, a.minsize)
    pairs = []
    for k, v in E.items():
        if k in T:
            for p in v:
                pairs.append((p, T[k][0], os.path.getsize(p)))
    tot = sum(s for _, _, s in pairs)
    print('\n读法 A：与 task 里逐字节相同的文件 **%d 个 / %.1f MB**' % (len(pairs), tot / 1e6))
    for p, q, s in sorted(pairs, key=lambda x: -x[2])[:20]:
        print('  %7.2f MB  %s' % (s / 1e6, os.path.relpath(p, a.root)))
        print('               ≡ %s' % os.path.relpath(q, a.root))
    if a.delete and pairs:
        # 只删 experiments 侧，且删前删后都验：内容必在 task 侧还在
        freed = 0
        for p, q, s in pairs:
            if not os.path.exists(q):
                print('  ★ 跳过（task 侧不见了）%s' % p)
                continue
            os.remove(p)
            freed += s
        print('\n已删除 experiments 侧副本 %d 个，释放 %.1f MB' % (len(pairs), freed / 1e6))
        bad = [(p, q) for p, q, _ in pairs if os.path.exists(p) or not os.path.exists(q)]
        print('复核：task 侧全部仍在、experiments 侧已清空 —— %s'
              % ('是 ✓' if not bad else '否 ★ %s' % bad[:3]))
    print('\n读法 B：工作目录 vs 成品包（内容不同，不能当备份删）')
    for d in sorted(os.listdir(exp)):
        full = os.path.join(exp, d)
        if not os.path.isdir(full):
            continue
        n = sum(len(fs) for _, _, fs in os.walk(full))
        human = []
        for r, _, fs in os.walk(full):
            for f in fs:
                p = os.path.join(r, f).lower()
                if any(k in p for k in HUMAN_HINT):
                    human.append(os.path.relpath(os.path.join(r, f), full))
        if human:
            print('  experiments\\%-18s %3d 文件，含人工作品 %d 个（例：%s）'
                  % (d, n, len(human), ', '.join(human[:3])))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
