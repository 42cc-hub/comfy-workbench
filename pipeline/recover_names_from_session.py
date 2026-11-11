# 从会话日志（已解压的 jsonl）里恢复被删文件名：只要真实 UTF-8、含中文的 txt/pptx 名
import json
import os
import re
import sys

P = r'G:\ComfyUI_new\agent_work\pixiv_publishing\_sess_tmp.jsonl'
DST = r'G:\ComfyUI_new\agent_work\pixiv_publishing\deleted_output_names.txt'
CJK = re.compile(r'[\u4e00-\u9fff]')
SUFFIX = re.compile(r'[^\s`"\'\[\]()<>|]{2,60}\.(?:txt|pptx)')

good = set()
mangled = 0


def walk(o):
    global mangled
    if isinstance(o, str):
        for m in SUFFIX.finditer(o):
            s = m.group(0).strip()
            if '\ufffd' in s or '?' in s or '*' in s:
                mangled += 1
                continue
            if CJK.search(s):
                good.add(s)
    elif isinstance(o, dict):
        for v in o.values():
            walk(v)
    elif isinstance(o, list):
        for v in o:
            walk(v)


lines = 0
with open(P, encoding='utf-8', errors='replace') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            walk(json.loads(line))
        except Exception:
            walk(line)
        lines += 1

sel = sorted(good)
with open(DST, 'w', encoding='utf-8', newline='\n') as f:
    f.write('# 会话日志里恢复的 txt/pptx 名字（已滤掉乱码条目）共 %d 条\n' % len(sel))
    for s in sel:
        f.write(s + '\n')
print('lines=%d recovered=%d mangled_skipped=%d -> %s' % (lines, len(sel), mangled, DST))
try:
    os.remove(P)
    print('temp removed')
except OSError:
    pass
