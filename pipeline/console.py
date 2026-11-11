#!/usr/bin/env python3
"""控制台输出卫生：中文 Windows 控制台默认 GBK，`✓`/`✗` 会把脚本直接弄崩（2026-11-11 实测）。

`✓`(U+2713)/`✗`(U+2717) 不在 GBK 码表里：`print` 到 cp936 的 stdout/stderr 抛
`UnicodeEncodeError: 'gbk' codec can't encode character '\\u2717'`，整个命令中断。

用法（在脚本入口最早处调用一次）：

    import console
    console.setup()

它做两件事：
  1. `reconfigure(errors="replace")` —— 兜底，任何无法编码的字符变成 `?` 而不是异常；
  2. 用一个代理 writer 把 `✓/✗` 换成 `[OK]/[X]`（保住信号，别只剩问号）。

只影响进程内的 stdout/stderr，不改控制台代码页、不改文件编码。
"""
from __future__ import annotations

import sys

_ASCII_MARK = {"✓": "[OK]", "✔": "[OK]", "✗": "[X]", "✘": "[X]", "★": "*", "☆": "*"}


class _SafeWriter:
    def __init__(self, stream):
        self._stream = stream

    def write(self, text):
        if isinstance(text, str):
            for mark, repl in _ASCII_MARK.items():
                text = text.replace(mark, repl)
        return self._stream.write(text)

    def __getattr__(self, name):
        return getattr(self._stream, name)


def safe(value) -> str:
    """把字符串里的会被 GBK 拒绝的记号换成 ASCII（写文件/JSON 场景可不用）。"""
    text = str(value)
    for mark, repl in _ASCII_MARK.items():
        text = text.replace(mark, repl)
    return text


def setup() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    if not isinstance(sys.stdout, _SafeWriter):
        sys.stdout = _SafeWriter(sys.stdout)
    if not isinstance(sys.stderr, _SafeWriter):
        sys.stderr = _SafeWriter(sys.stderr)
