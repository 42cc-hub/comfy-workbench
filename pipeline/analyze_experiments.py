#!/usr/bin/env python3
"""experiments/ 清理决策分析（只读，不删任何东西）。

给每个目录判定四类信号，据此给"留/可删/需判断"的建议：
  · **手改件**：`ps/`、`canvas*`、`annotation.json`、`layer_L*`、`*_ps.png`、`mask_user*`
    —— 人画的东西**不可复现**，一律必留（2026-09-25 那次事故就是删了这类）。
  · **被文档引用**：其它 .md 提到该目录名 ⇒ 删了会让文档断链。
  · **可复现性**：目录里有没有 .py / wf_*.json（有配方就能重跑，删的是产物不是结果）。
  · **体量/新旧**：多大、最后动过是什么时候。

用法：python analyze_experiments.py [--root DIR] [--md OUT.md]
"""
from __future__ import annotations

import argparse
import os
import time

ROOT_DEFAULT = r'G:\ComfyUI_new\agent_work\pixiv_publishing'


def human_marks(name: str) -> bool:
    """是否是**不可复现的人工作品**。

    ⚠ 关键词表必须精确：第一版把 `paint` 也放进来，于是 `run_repaint.py`、`inpaint.py`、
    `repaint.log`、`repaint_grid.png` 全被算成"手改件"（`armbinder_rp` 因此虚报 17 处）。
    保护名单里混进脚本产物会让人误判"这个目录有宝贝不能删"，比漏报更危险。
    只认真正的**人给过的 2D 输入**与其落盘记录：
      · `ps/` 目录（Photoshop 交接区）
      · `canvas*/` + `annotation.json`（human_canvas 的会话与图层）
      · `layer_L*.png`（人画的蒙版图层）
      · `*_ps.png` / `*_ps_*`（PS 手改后另存的文件）
      · `mask_user*.png` / `hand_mask*`（人画的蒙版）
    """
    p = name.replace('\\', '/').lower()
    parts = p.split('/')
    if 'ps' in parts[:-1] or 'ps_edit' in parts[:-1]:
        return True
    base = parts[-1]
    if base == 'annotation.json' or base == 'done.txt':
        return True
    if base.startswith('layer_l') and base.endswith('.png'):
        return True
    if base.startswith('mask_user') or base.startswith('hand_mask'):
        return True
    if '_ps.' in base or '_ps_' in base:
        return True
    if 'canvas' in base and base.endswith(('.png', '.json')):
        return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', default=ROOT_DEFAULT)
    ap.add_argument('--md', default='')
    a = ap.parse_args()
    exp = os.path.join(a.root, 'experiments')
    # 文档引用计数（整个项目里的 .md / .js / .user.js）
    docs = []
    for r, ds, fs in os.walk(a.root):
        ds[:] = [d for d in ds if d not in ('__pycache__', '.git')]
        for f in fs:
            if f.endswith(('.md', '.js')):
                docs.append(os.path.join(r, f))
    texts = {}
    for p in docs:
        try:
            texts[p] = open(p, encoding='utf-8', errors='ignore').read()
        except OSError:
            pass

    rows = []
    for d in sorted(os.listdir(exp)):
        full = os.path.join(exp, d)
        if not os.path.isdir(full):
            continue
        n = png = py = js = md = 0
        size = 0
        mtime = 0.0
        human = []
        for r, ds, fs in os.walk(full):
            ds[:] = [x for x in ds if x != '__pycache__']
            for f in fs:
                p = os.path.join(r, f)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                n += 1
                size += st.st_size
                mtime = max(mtime, st.st_mtime)
                if f.endswith('.png'):
                    png += 1
                elif f.endswith('.py'):
                    py += 1
                elif f.endswith('.json'):
                    js += 1
                elif f.endswith('.md'):
                    md += 1
                if human_marks(p.replace(a.root, '')):
                    human.append(os.path.relpath(p, full))
        refs = sum(1 for t in texts.values() if d in t)
        rows.append(dict(name=d, mb=size / 1e6, n=n, png=png, py=py, js=js, md=md,
                         mtime=time.strftime('%m-%d %H:%M', time.localtime(mtime)),
                         human=human[:6], nh=len(human), refs=refs))
    rows.sort(key=lambda r: -r['mb'])

    def verdict(r):
        if r['nh']:
            return '必留（含人工作品 %d）' % r['nh']
        if r['md'] and r['png'] == 0 and r['mb'] < 1:
            return '留（笔记目录）'
        if r['refs'] >= 2:
            return '留意（被 %d 篇文档引用）' % r['refs']
        if r['png'] and (r['py'] or r['js']):
            return '可删（产物，有脚本/配方可复现）'
        if r['py'] and not r['png']:
            return '留（工具脚本）'
        return '需你判断'

    lines = []
    lines.append('| 目录 | MB | 文件 | PNG | py | json | 最后改动 | 文档引用 | 手改件 | 建议 |')
    lines.append('|---|---|---|---|---|---|---|---|---|---|')
    tot = 0.0
    del_mb = 0.0
    for r in rows:
        lines.append('| `%s` | %.1f | %d | %d | %d | %d | %s | %d | %d | %s |'
                     % (r['name'], r['mb'], r['n'], r['png'], r['py'], r['js'],
                        r['mtime'], r['refs'], r['nh'], verdict(r)))
        tot += r['mb']
        if verdict(r).startswith('可删'):
            del_mb += r['mb']
    print('\n'.join(lines))
    print('\nexperiments 合计 %.1f MB；其中"可删"建议项合计 %.1f MB' % (tot, del_mb))
    print('\n== 含手改件的目录（不可复现，优先保护）==')
    for r in rows:
        if r['nh']:
            print('  %-28s %d 处，例：%s' % (r['name'], r['nh'], ', '.join(r['human'][:3])))
    if a.md:
        with open(a.md, 'w', encoding='utf-8') as fh:
            fh.write('# experiments/ 清理决策表（%s 生成，只读分析）\n\n'
                     % time.strftime('%Y-%m-%d %H:%M'))
            fh.write('\n'.join(lines))
            fh.write('\n\nexperiments 合计 %.1f MB；"可删"建议项合计 %.1f MB\n' % (tot, del_mb))
        print('\n→ 表格已写入 %s（可在这份文件上直接标注留/删）' % a.md)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
