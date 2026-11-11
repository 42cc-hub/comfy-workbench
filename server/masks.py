"""蒙版口径归一：repaint 模板只吃红通道（ImageToMask(channel='red')）。

画布上为了分色用蓝色/深色笔刷涂的图层，红通道≈0 ⇒ 蒙版全黑 ⇒ 重绘静默不生效。
这里做两件事：
  normalize_for_repaint(path, tag) —— 派发前把蒙版归一成「白=重绘区」的 RGB PNG：
    红通道够用 → 原样；红通道空但 alpha 有料（画布图层）→ alpha 转白；否则退到最大通道；
    全部为空 → 抛 MaskError，不再静默空转。
  binary_from_layer(path)          —— 画布图层 → 二值蒙版（wb_tool mask {from_layer} 用）。
"""
import shutil
from pathlib import Path

from PIL import Image, ImageChops

import config

THRESH_RGB = 127      # 彩色/灰度通道：>127 算画到
THRESH_ALPHA = 8      # alpha：>8 就算画到（浅色/羽化笔刷也别漏）
MIN_COVER = 0.005     # 白区 <0.5% 视为空蒙版


class MaskError(RuntimeError):
    pass


def _frac(ch):
    hist = ch.histogram()
    total = ch.width * ch.height
    return sum(hist[THRESH_RGB + 1:]) / total if total else 0.0


def _frac_alpha(ch):
    hist = ch.histogram()
    total = ch.width * ch.height
    return sum(hist[THRESH_ALPHA + 1:]) / total if total else 0.0


def _max_channel(im):
    r, g, b = im.getchannel("R"), im.getchannel("G"), im.getchannel("B")
    return ImageChops.lighter(ImageChops.lighter(r, g), b)


def stats(path):
    """各口径的白区占比：red / alpha / max。"""
    with Image.open(path) as im:
        rgba = im.convert("RGBA")
    return {"red": round(_frac(rgba.getchannel("R")), 4),
            "alpha": round(_frac_alpha(rgba.getchannel("A")), 4),
            "max": round(_frac(_max_channel(rgba)), 4)}


def _binary_from_channel(ch):
    return ch.point(lambda v: 255 if v > THRESH_RGB else 0)


def binary_from_layer(path):
    """画布图层 → 二值蒙版（L 模式）：透明背景用 alpha，不透明就退到最大通道。"""
    with Image.open(path) as im:
        rgba = im.convert("RGBA")
    a = rgba.getchannel("A")
    alpha_frac = _frac_alpha(a)
    if MIN_COVER <= alpha_frac <= 0.995:          # 有透明背景：就是画布图层
        src = a.point(lambda v: 255 if v > THRESH_ALPHA else 0)
    else:
        src = _binary_from_channel(_max_channel(rgba))
    return src


def _mask_dir(tag):
    d = Path(config.RUNTIME_DIR) / "maskfix" / str(tag)
    d.mkdir(parents=True, exist_ok=True)
    return d


def normalize_for_repaint(path, tag="job"):
    """返回 (可用作 mask_image 的路径, 说明 dict)；空蒙版抛 MaskError。"""
    st = stats(path)
    if st["red"] >= MIN_COVER:
        return path, {"mode": "red", **st}
    out_dir = _mask_dir(tag)
    out = out_dir / "mask_from_alpha.png"
    band = binary_from_layer(path)
    if _frac(band) >= MIN_COVER:
        mode = "alpha" if MIN_COVER <= st["alpha"] <= 0.995 else "max"
        band.convert("RGB").save(out, "PNG")
        return str(out), {"mode": mode, "from": str(path), **st}
    raise MaskError(
        f"蒙版是空的：红通道白区 {st['red'] * 100:.2f}%、alpha {st['alpha'] * 100:.2f}%、"
        f"最大通道 {st['max'] * 100:.2f}%（阈值 {MIN_COVER * 100:.1f}%）。"
        "repaint 模板只取红通道，画布上用蓝色/深色笔刷涂的图层等于没涂。"
        "→ 用亮色/白色笔刷重涂，或先 wb_tool {name:\"mask\", args:{from_layer:\"@M06\"}} 转成二值蒙版再当 mask_image")


def cleanup(tag):
    d = Path(config.RUNTIME_DIR) / "maskfix" / str(tag)
    shutil.rmtree(d, ignore_errors=True)
