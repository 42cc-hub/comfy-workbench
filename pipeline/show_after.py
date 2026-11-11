"""在会话文本里，打印关键词**之后**的一段内容（用于把被截断的提示词读全）。

用法：python show_after.py <zstd> <关键词> <字符数> [--occurrence N]
"""
import os
import subprocess
import sys

ZSTD = r'E:\miniconda3\Library\bin\zstd.exe'
p, key, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
raw = subprocess.run([ZSTD, '-dc', p], capture_output=True, timeout=900).stdout
text = raw.decode('utf-8', errors='replace')
i = text.find(key)
if i < 0:
    raise SystemExit('没找到关键词')
print(text[i:i + n])
