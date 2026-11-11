"""从会话日志里挖出含指定关键词的字符串（按长度排序），用来还原当时的提示词/工作流。

用法：python extract_from_session.py <zstd路径> 关键词 [--top 3] [--maxlen 4000]
"""
import argparse
import json
import os
import subprocess

ZSTD = r'E:\miniconda3\Library\bin\zstd.exe'


def walk(o, out):
    if isinstance(o, str):
        out.append(o)
    elif isinstance(o, dict):
        for v in o.values():
            walk(v, out)
    elif isinstance(o, list):
        for v in o:
            walk(v, out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('zstd')
    ap.add_argument('key')
    ap.add_argument('--top', type=int, default=3)
    ap.add_argument('--maxlen', type=int, default=4000)
    args = ap.parse_args()

    raw = subprocess.run([ZSTD, '-dc', args.zstd], capture_output=True, timeout=900).stdout
    text = raw.decode('utf-8', errors='replace')
    found = []
    for ln in text.splitlines():
        if args.key not in ln:
            continue
        try:
            obj = json.loads(ln)
        except Exception:
            continue
        strs = []
        walk(obj, strs)
        for s in strs:
            if args.key in s:
                found.append(s)
    # 去重、按长度排序
    uniq = sorted(set(found), key=len, reverse=True)
    print('含 "%s" 的字符串共 %d 个（去重后），最长的 %d 个：\n' % (args.key, len(uniq), args.top))
    for i, s in enumerate(uniq[:args.top], 1):
        print('=' * 30, 'NO.%d  len=%d' % (i, len(s)), '=' * 30)
        print(s[:args.maxlen])
        print()


if __name__ == '__main__':
    main()
