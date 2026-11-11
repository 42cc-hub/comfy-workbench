#!/usr/bin/env python3
"""控制台输出卫生：中文 Windows 控制台默认 GBK，`✓`/`✗` 会把脚本直接弄崩（2026-11-11 实测）。

`✓`(U+2713)/`✗`(U+2717) 不在 GBK 码表里：`print` 到 cp936 的 stdout/stderr 抛
`UnicodeEncodeError: 'gbk' codec can't encode character '\\u2717'`，整个命令中断。

用法（在脚本入口最早处调用一次）：

    import console
    console.setup()

它做两件事：
  1. **管道/重定向输出改 UTF-8**（agent 抓管道按 UTF-8 解码，GBK 字节流会让中文变乱码）；
     真实控制台（isatty）保留 GBK，人眼看到的仍是中文；两种情况都 `errors="replace"` 兜底；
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


def _configure(stream) -> None:
    """管道/重定向 → UTF-8（调用方多半按 UTF-8 解码）；真实控制台 → 保留本地编码（GBK 里中文能读）。

    2026-11-11 第二个坑：只在 TTY 保留 GBK 不够 —— agent 的 harness 抓管道按 UTF-8 解码，
    GBK 字节流中文全变乱码，`[OK]` 之外什么都读不到。
    """
    try:
        is_tty = bool(stream.isatty())
    except Exception:
        is_tty = False
    try:
        if not is_tty:
            stream.reconfigure(encoding="utf-8", errors="replace")
        else:
            stream.reconfigure(errors="replace")
    except Exception:
        pass


def setup() -> None:
    _configure(sys.stdout)
    _configure(sys.stderr)
    if not isinstance(sys.stdout, _SafeWriter):
        sys.stdout = _SafeWriter(sys.stdout)
    if not isinstance(sys.stderr, _SafeWriter):
        sys.stderr = _SafeWriter(sys.stderr)
