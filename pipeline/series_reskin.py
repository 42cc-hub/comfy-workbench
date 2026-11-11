#!/usr/bin/env python3
"""系列图「换人重绘」取参：从一组 PNG 里抽 prompt / seed / 尺寸，替换角色提示词段，导出 JSON。

为什么固定下来（2026-11-10，维护者收编自 `agent_work/scripts/series_reskin.py`）：
做 serial9→符玄、serial7→流萤 时各写了一个几乎一样的临时脚本，只是替换对不同；
该素材目录还剩 9 组同类活儿，再重复手写没有意义。原型由绘画作业会话提出，验过后收进 pipeline。

只做「读 + 替换 + 写 JSON」，不碰 ComfyUI、不排图；排图仍由 wb_run 逐张做（seed/size 从 JSON 取）。

用法：
    # 1) 只看这批图里有什么（不替换）
    python series_reskin.py --dir C:\\...\\pixiv_art_prob --glob "serial7*.png" --list

    # 2) 直接给一对替换
    python series_reskin.py --dir <D> --glob "serial7*.png" \\
        --from "(lumine \\(genshin impact\\):1.5), (long blonde hair:1.5)" \\
        --to   "(firefly \\(honkai: star rail\\):1.5), (long silvery white hair:1.45)" \\
        --out  spec/serial7_firefly.json

    # 3) 多条替换（推荐：角色 tag 常有好几种写法）
    python series_reskin.py --dir <D> --glob "serial9*.png" --map maps/serial9.json --out out.json
    # maps/serial9.json = [["from1","to1"], ["from2","to2"], ...]

    # 4) 自测（不依赖真实素材）
    python series_reskin.py --selftest

输出 JSON：[{file, seed, w, h, prompt, neg, loras, replaced}, ...]
退出码：0 正常；2 参数/输入问题（无匹配图、替换对不成对等）。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys

from PIL import Image

PNG_TEXT_KEYS = ("prompt", "workflow")


def load_graph(path: str) -> dict:
    """读 PNG 内嵌的 ComfyUI **API 形态**工作流；读不到/是 UI 形态就返回 {}。"""
    im = Image.open(path)
    raw = None
    for k in PNG_TEXT_KEYS:
        if k in im.info:
            raw = im.info[k]
            break
    if not raw:
        return {}
    try:
        d = json.loads(raw)
    except Exception:
        return {}
    if "nodes" in d and isinstance(d.get("nodes"), list):   # UI 形态 {nodes:[...]}/links 不认
        return {}
    return d


def parse_graph(g: dict) -> dict:
    prompt = neg = seed = w = h = None
    loras: list[str] = []
    for node in g.values():
        if not isinstance(node, dict):
            continue
        ct = node.get("class_type")
        ins = node.get("inputs") or {}
        if ct == "CLIPTextEncode":
            t = ins.get("text") or ""
            low = t.lower()
            if neg is None and ("worst quality" in low or "low quality" in low):
                neg = t
            elif prompt is None:
                prompt = t
        elif ct in ("KSampler", "KSamplerAdvanced"):
            if seed is None:
                seed = ins.get("seed")
        elif ct in ("EmptyLatentImage", "EmptySD3LatentImage"):
            w = ins.get("width") or w
            h = ins.get("height") or h
        elif ct == "LoraLoader":
            n = ins.get("lora_name")
            if n:
                loras.append(n)
        elif ct == "UNETLoader":
            loras.append("unet:" + str(ins.get("unet_name")))
    return {"prompt": prompt, "neg": neg, "seed": seed, "w": w, "h": h, "loras": loras}


def collect(directory: str, pattern: str) -> list[dict]:
    files = sorted(glob.glob(os.path.join(directory, pattern)))
    if not files:
        raise SystemExit(2)
    rows = []
    for f in files:
        info = parse_graph(load_graph(f))
        rows.append({"file": os.path.basename(f), "seed": info["seed"], "w": info["w"], "h": info["h"],
                     "prompt": info["prompt"], "neg": info["neg"], "loras": info["loras"], "replaced": 0})
    return rows


def apply_map(text: str, pairs: list[list[str]]) -> tuple[str, int]:
    n = 0
    for pair in pairs:
        if len(pair) != 2:
            raise SystemExit(2)
        src, dst = pair
        if src and src in text:
            n += text.count(src)
            text = text.replace(src, dst)
    return text, n


def selftest() -> int:
    """造两张带 API 工作流的 PNG，验：正负向分离、seed/尺寸、替换计数、无 prompt 的图。"""
    import tempfile

    graph = {
        "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "(lumine \\(genshin impact\\):1.5), (long blonde hair:1.5), beach"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "worst quality, low quality, extra fingers"}},
        "3": {"class_type": "KSampler", "inputs": {"seed": 955388790, "steps": 30}},
        "4": {"class_type": "EmptyLatentImage", "inputs": {"width": 832, "height": 1216}},
        "5": {"class_type": "LoraLoader", "inputs": {"lora_name": "character\\deepseek_whale_girl.safetensors"}},
        "6": {"class_type": "UNETLoader", "inputs": {"unet_name": "anima-base-v1.0.safetensors"}},
    }
    with tempfile.TemporaryDirectory() as d:
        from PIL.PngImagePlugin import PngInfo
        for name, payload in (("serialT1.png", graph), ("serialT2.png", None)):
            info = PngInfo()
            if payload:
                info.add_text("prompt", json.dumps(payload))
            Image.new("RGB", (8, 8), (10, 20, 30)).save(os.path.join(d, name), pnginfo=info)

        rows = collect(d, "serialT*.png")
        assert len(rows) == 2, rows
        r1 = [r for r in rows if r["file"] == "serialT1.png"][0]
        r2 = [r for r in rows if r["file"] == "serialT2.png"][0]
        assert r1["seed"] == 955388790, r1
        assert (r1["w"], r1["h"]) == (832, 1216), r1
        assert r1["prompt"].startswith("(lumine"), r1["prompt"]
        assert "worst quality" in (r1["neg"] or ""), r1["neg"]
        assert r1["loras"] == ["character\\deepseek_whale_girl.safetensors", "unet:anima-base-v1.0.safetensors"], r1["loras"]
        assert r2["prompt"] is None, r2

        pairs = [["(lumine \\(genshin impact\\):1.5), (long blonde hair:1.5)",
                  "(firefly \\(honkai: star rail\\):1.5), (long silvery white hair:1.45)"]]
        text, n = apply_map(r1["prompt"], pairs)
        assert n == 1 and text.startswith("(firefly") and "beach" in text, (n, text)

        # 没替换上的情况必须能报出来（0 命中）
        _, n0 = apply_map(r1["prompt"], [["不存在的角色:1.2", "x"]])
        assert n0 == 0

        # --map 文件读取 + 导出 JSON 走一遍 argv 主路径
        mapp = os.path.join(d, "map.json")
        with open(mapp, "w", encoding="utf-8") as fh:
            json.dump(pairs, fh, ensure_ascii=False)
        outp = os.path.join(d, "out.json")
        rc = main(["--dir", d, "--glob", "serialT1*.png", "--map", mapp, "--out", outp, "--quiet"])
        assert rc == 0, rc
        got = json.load(open(outp, encoding="utf-8"))
        assert got[0]["replaced"] == 1 and got[0]["prompt"].startswith("(firefly"), got
    print("selftest ok")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="系列图换人：抽 prompt/seed/尺寸 + 文本替换 + 导出 JSON")
    ap.add_argument("--dir", help="图片目录")
    ap.add_argument("--glob", default="*.png", help="文件名模式，默认 *.png")
    ap.add_argument("--map", help="替换对 JSON：[[\"from\",\"to\"], ...]")
    ap.add_argument("--from", dest="src", help="单条替换：原文")
    ap.add_argument("--to", dest="dst", help="单条替换：新文")
    ap.add_argument("--out", help="输出 JSON 路径（不填则只打印）")
    ap.add_argument("--list", action="store_true", help="只列出每张图的 seed/尺寸/是否有 prompt")
    ap.add_argument("--selftest", action="store_true", help="自测（造临时 PNG，不读真实素材）")
    ap.add_argument("--quiet", action="store_true", help="不打印逐图明细（自测/脚本用）")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if not args.dir:
        ap.error("除 --selftest 外必须给 --dir")

    pairs: list[list[str]] = []
    if args.map:
        with open(args.map, encoding="utf-8") as fh:
            pairs += json.load(fh)
    if args.src or args.dst:
        if not (args.src and args.dst):
            ap.error("--from 与 --to 必须成对给")
        pairs.append([args.src, args.dst])
    if not args.list and not pairs:
        ap.error("要么 --list 看内容，要么给 --map / --from+--to 做替换")

    files = sorted(glob.glob(os.path.join(args.dir, args.glob)))
    if not files:
        print(f"!! {os.path.join(args.dir, args.glob)} 没有匹配到图片", file=sys.stderr)
        return 2

    rows = []
    for f in files:
        info = parse_graph(load_graph(f))
        row = {"file": os.path.basename(f), "seed": info["seed"], "w": info["w"], "h": info["h"],
               "prompt": info["prompt"], "neg": info["neg"], "loras": info["loras"], "replaced": 0}
        if pairs and info["prompt"]:
            row["prompt"], row["replaced"] = apply_map(info["prompt"], pairs)
        rows.append(row)
        if not args.quiet:
            flag = "PROMPT" if info["prompt"] else "no-prompt"
            print(f"{row['file']:<24} seed={str(row['seed']):<12} {str(row['w'])}x{str(row['h']):<6} "
                  f"{flag:<9} replaced={row['replaced']}")

    if args.out and not args.list:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=1)
        if not args.quiet:
            print(f"\n→ {args.out}（{len(rows)} 条）")

    missing = [r["file"] for r in rows if not r["prompt"]]
    if missing:
        print(f"⚠ {len(missing)} 张没有可读 prompt：{', '.join(missing[:5])}{' ...' if len(missing) > 5 else ''}")
    if pairs:
        zero = [r["file"] for r in rows if r["replaced"] == 0]
        if zero:
            print(f"⚠ {len(zero)} 张一条都没替换上（替换对可能没匹配到原文）：{', '.join(zero[:5])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
