#!/usr/bin/env python3
"""搬家后的路径修正：把被移动目录里硬编码的旧绝对路径改成新路径。

背景：2026-09-28 把 7 个含 job.json 的实验目录从 `experiments/` 搬到 `task/` 并改名
（`<名称><YYYYMMDD>`）。这些目录里的大量脚本把自己的绝对路径写死在头部
（`T = r'...\\experiments\\wall_arrest'`），搬家后一跑就废 —— 这是搬家的必然后果，
必须一起收尾，否则等于给以后埋 70 个哑弹。

只改 **.py**（代码，会真被执行）；散文/笔记里的历史路径**不动**（它们是当时的记录，
且 .md 里的路径不影响运行）。用 Python 读写以保住 UTF-8 中文注释
（PowerShell 的 Get-Content/Set-Content 会把中文变成乱码，本项目有前科）。
"""
from __future__ import annotations

import os

ROOT = r'G:\ComfyUI_new\agent_work\pixiv_publishing'
BASE = ROOT + r'\experiments'
NEW = ROOT + r'\task'

MOVED = [
    ('midautumn_5k', 'midautumn_5k20260926'),
    ('feeding_play', 'feeding_play20260927'),
    ('toilet_care', 'toilet_care20260927'),
    ('puffy_binding', 'puffy_binding20260925'),
    ('recovered_20260925', 'recovered_20260925'),
    ('wall_arrest', 'wall_arrest20260925'),
    ('qingque_mahjong', 'qingque_mahjong20260927'),
]


def main() -> int:
    subs = []
    for old, new in MOVED:
        subs.append((BASE + '\\' + old, NEW + '\\' + new))          # 反斜杠形态
        subs.append((BASE.replace('\\', '/') + '/' + old,
                     NEW.replace('\\', '/') + '/' + new))            # 正斜杠形态
    changed, scanned = [], 0
    for r, ds, fs in os.walk(ROOT):
        ds[:] = [d for d in ds if d not in ('__pycache__', '.git')]
        for f in fs:
            if not f.endswith('.py'):
                continue
            p = os.path.join(r, f)
            scanned += 1
            try:
                t = open(p, encoding='utf-8').read()
            except (UnicodeDecodeError, OSError):
                continue
            o = t
            for a, b in subs:
                if a in t:
                    t = t.replace(a, b)
            if t != o:
                open(p, 'w', encoding='utf-8', newline='').write(t)
                changed.append((p, sum(o.count(a) for a, _ in subs)))
    print('扫描 .py %d 个，改写 %d 个：' % (scanned, len(changed)))
    for p, n in sorted(changed):
        print('   %-72s %d 处' % (p.replace(ROOT + '\\', ''), n))
    # 复查：还有没有残留
    left = []
    for r, ds, fs in os.walk(ROOT):
        ds[:] = [d for d in ds if d not in ('__pycache__', '.git')]
        for f in fs:
            if not f.endswith('.py'):
                continue
            p = os.path.join(r, f)
            try:
                t = open(p, encoding='utf-8').read()
            except (UnicodeDecodeError, OSError):
                continue
            for a, _ in subs:
                if a in t:
                    left.append((p, a))
    print('\n残留旧路径的 .py：%d 个' % len(left))
    for p, a in left[:10]:
        print('   %s  ← %s' % (p.replace(ROOT + '\\', ''), a[-30:]))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
