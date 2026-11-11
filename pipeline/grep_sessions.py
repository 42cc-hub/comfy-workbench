"""在会话记录（zstd 压缩的 jsonl）里搜关键词，找回"用户曾经让我做过某事"的记录。

用法：
    python grep_sessions.py 项目目录关键字1 关键字2 ...
例：python grep_sessions.py "G-ComfyUI_new" 复现 拉拉队 応援

会遍历 ~/.dsh/sessions/<项目>/ 下所有 *.zstd，用 zstd -dc 解压后在文本里找关键字，
命中时打印会话目录 + 行号（jsonl 行号）+ 命中片段（截断）。
"""
import glob
import os
import subprocess
import sys

ZSTD = r'E:\miniconda3\Library\bin\zstd.exe'
ROOT = os.path.join(os.environ['USERPROFILE'], '.dsh', 'sessions')

proj = sys.argv[1]
keys = sys.argv[2:]
base = None
for d in os.listdir(ROOT):
    if proj.lower() in d.lower():
        base = os.path.join(ROOT, d)
        break
if not base:
    raise SystemExit('找不到项目目录: %s' % proj)

files = sorted(glob.glob(os.path.join(base, '**', '*.zstd'), recursive=True),
               key=lambda p: os.path.getsize(p), reverse=True)
total_hits = 0
for p in files:
    if os.path.getsize(p) < 40_000:      # 太小的会话跳过
        continue
    try:
        raw = subprocess.run([ZSTD, '-dc', p], capture_output=True, timeout=600).stdout
    except Exception as e:
        print('!! 解压失败', p, e)
        continue
    text = raw.decode('utf-8', errors='replace')
    lines = text.splitlines()
    hits = []
    for i, ln in enumerate(lines, 1):
        if all(k in ln for k in keys):
            hits.append((i, ln))
    if hits:
        total_hits += len(hits)
        print('=== %s  (%.1f MB, %d 行, 命中 %d)' % (p.replace(ROOT, '~'), os.path.getsize(p) / 1e6, len(lines), len(hits)))
        for i, ln in hits[:6]:
            s = ln.strip()
            # 把命中处前后各截 200 字，便于阅读
            k = keys[0]
            j = s.find(k)
            print('   L%-6d ...%s...' % (i, s[max(0, j - 200):j + 260].replace('\\n', ' ')))
print('\n总命中 %d' % total_hits)
