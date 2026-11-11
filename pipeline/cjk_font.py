"""PIL 画中文标签用。

**为什么需要**：`ImageDraw.text()` 不指定 `font=` 时用的是 PIL 内置位图字体，
它**只有 ASCII 字形** —— 中文会渲染成豆腐块/问号（2026-09-25 用户发现合并图上的标签乱码）。

用法：
    import sys; sys.path.insert(0, r'G:\\ComfyUI_new\\agent_work\\pixiv_publishing\\pipeline')
    from cjk_font import font
    d.text((x, y), '中文标签', fill=(255, 220, 80), font=font(18))
"""
from __future__ import annotations

from PIL import ImageFont

CANDIDATES = [
    r'C:\Windows\Fonts\msyh.ttc',      # Microsoft YaHei（首选，字面干净）
    r'C:\Windows\Fonts\msyhbd.ttc',
    r'C:\Windows\Fonts\simhei.ttf',    # SimHei
    r'C:\Windows\Fonts\simsun.ttc',    # SimSun
    r'C:\Windows\Fonts\Deng.ttf',      # 等线
    r'C:\Windows\Fonts\msjh.ttc',      # 微软正黑（繁中）
]
_cache: dict[int, ImageFont.FreeTypeFont] = {}


def font(size: int = 16):
    """返回能画中文的字体对象；都加载不了时退回默认字体（会出豆腐块，但不会崩）。"""
    if size in _cache:
        return _cache[size]
    for path in CANDIDATES:
        try:
            f = ImageFont.truetype(path, size)
            _cache[size] = f
            return f
        except Exception:
            continue
    f = ImageFont.load_default()
    _cache[size] = f
    return f


if __name__ == '__main__':
    import os
    for p in CANDIDATES:
        print('%-34s %s' % (p, 'OK' if os.path.exists(p) else '-'))
    print('selected:', font(18).getname())
