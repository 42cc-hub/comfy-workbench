#!/usr/bin/env python3
"""投稿审计：扫出所有 job.json，区分已发布/未发布，并查三个已知坑。

为什么值得一个独立脚本（每个坑都真实踩过）：
  · **JSON 能否解析**：note 里混进 ASCII 双引号会把字符串截断（2026-09-28 我自己踩过）；
  · **列出的图是否真在 job.json 同目录**：bridge 的 `/file?name=` 只从 job.json 所在目录取图，
    图不在那里就是 404（0928 那次栽在这）；
  · **tags 结构**：裸列表 `tags:[...]` 会被 userscript 忽略 ⇒ 标签 0/10，必须
    `tags:{recommended,custom}`。

用法：python audit_jobs.py [--root G:\\...\\agent_work]
"""
from __future__ import annotations

import argparse
import json
import os
import time

ROOT_DEFAULT = r'G:\ComfyUI_new\agent_work'


def check(path: str) -> dict:
    d = os.path.dirname(path)
    r = {'path': path, 'dir': d, 'mtime': os.path.getmtime(path), 'id': '?', 'title': '?',
         'files': 0, 'missing': [], 'tags': '?', 'published': None, 'age': '?',
         'original': '?', 'log': os.path.exists(os.path.join(d, 'job.json.log')),
         'err': ''}
    try:
        j = json.load(open(path, encoding='utf-8'))
    except Exception as e:
        r['err'] = '%s: %s' % (type(e).__name__, str(e)[:80])
        return r
    r['id'] = j.get('id', '?')
    r['title'] = j.get('title', '?')
    fs = j.get('files') or []
    r['files'] = len(fs)
    for f in fs:
        n = f.get('name') or f.get('filename')
        if n and not os.path.exists(os.path.join(d, n)):
            r['missing'].append(n)
    t = j.get('tags')
    if isinstance(t, dict):
        r['tags'] = 'dict(%d)' % len(t.get('custom') or [])
    elif isinstance(t, list):
        r['tags'] = '裸列表(%d) ← 会被忽略' % len(t)
    else:
        r['tags'] = '缺失'
    pub = j.get('published')
    r['published'] = pub if isinstance(pub, str) and pub.startswith('http') else None
    s = j.get('settings') or {}
    r['age'] = s.get('ageLimit', '?')
    r['original'] = s.get('original', '?')
    return r


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', default=ROOT_DEFAULT)
    a = ap.parse_args()
    jobs = []
    for root, ds, fs in os.walk(a.root):
        ds[:] = [x for x in ds if x not in ('__pycache__', '.git')]
        for f in fs:
            if f == 'job.json':
                jobs.append(check(os.path.join(root, f)))
    jobs.sort(key=lambda r: r['mtime'])
    pub = [r for r in jobs if r['published']]
    unp = [r for r in jobs if not r['published']]
    print('共 %d 份 job.json：已发布 %d，未发布 %d\n' % (len(jobs), len(pub), len(unp)))

    def show(rows, tag):
        print('=' * 100)
        print('### %s ###' % tag)
        for r in rows:
            rel = r['path'].replace(a.root + '\\', '')
            when = time.strftime('%m-%d %H:%M', time.localtime(r['mtime']))
            print('%-62s %s' % (rel, when))
            print('    id=%-22s 图 %2d 张  标签 %s  定级 %s  original %s  bridge日志 %s'
                  % (r['id'], r['files'], r['tags'], r['age'], r['original'],
                     '有' if r['log'] else '无'))
            print('    标题: %s' % r['title'])
            if r['published']:
                print('    链接: %s' % r['published'])
            if r['missing']:
                print('    ★ 缺图 %d 个（bridge 的 /file 会 404）：%s'
                      % (len(r['missing']), ', '.join(r['missing'][:4])))
            if r['err']:
                print('    ★ JSON 解析失败：%s' % r['err'])
        print()

    show(unp, '未发布')
    show(pub, '已发布')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
