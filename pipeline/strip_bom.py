"""去掉文件开头的 UTF-8 BOM（2026-09-25：用 PS 的 Set-Content -Encoding UTF8 改脚本时会带上 BOM）。

用法：python strip_bom.py FILE [FILE...]
"""
import sys

for p in sys.argv[1:]:
    raw = open(p, 'rb').read()
    if raw.startswith(b'\xef\xbb\xbf'):
        open(p, 'wb').write(raw[3:])
        print('stripped BOM:', p)
    else:
        print('no BOM:', p)
