#!/usr/bin/env python3
"""重建 LoRA 触发词缓存 `pipeline/data/lora_trigger_words.txt`；`--inspect` 单看一个 LoRA。

为什么需要：原来那份缓存是某次性生成的、**没有生成器** —— 一旦 LoRA 改名/升级（例如 LoRA Manager
批量更新后 11 个文件换了名字），缓存里就留下**旧文件名的死键**。本脚本按同样格式整份重建，可反复执行。

`--inspect <名字>`（2026-11-10 收编绘画作业会话的 lora_inspect 需求）：
    有些 LoRA 的 `.metadata.json` 里 `trainedWords` 是空的，真触发词藏在 safetensors 头部的
    `__metadata__.ss_tag_frequency`（Kohya 训练时写进去的标签频次）。本模式把两处都读出来、按频次排序
    —— 实测查克拉蕾的真触发词 `claret flint (zenless zone zero)`（199/199 张）就是从这里挖出来的。

用法：
    python build_lora_trigger_words.py                       # 整份重建缓存
    python build_lora_trigger_words.py --inspect whale       # 按子串找一个 LoRA（大小写不敏感）
    python build_lora_trigger_words.py --inspect claret --top 20
    python build_lora_trigger_words.py --selftest            # 造假 safetensors 自测

缓存格式（与旧文件保持一致，读它的东西不用改）：
    ======...（100 个 =）
    NAME : <显示名>
    PATH : <相对 models/loras 的路径>
    BASE : <底模>
    WORDS: <触发词，逗号连接>
    TAGS : <civitai 标签>
    （空行）
退出码：0 正常；2 参数/找不到。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import struct
import sys

SEP = "=" * 100
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_LORAS = os.environ.get("LORAS_DIR") or r"G:\ComfyUI_new\models\loras"
DEFAULT_OUT = os.path.join(HERE, "data", "lora_trigger_words.txt")
MAX_HEADER = 100 * 1024 * 1024


# ---------- metadata ----------

def read_metadata(stem: str) -> dict:
    """读 `<stem>.metadata.json`（LoRA Manager 生成）；没有就返回 {}。"""
    mp = stem + ".metadata.json"
    if not os.path.exists(mp):
        return {}
    try:
        with open(mp, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except Exception:
        return {}


def read_safetensors_header(path: str) -> dict:
    """读 safetensors 头部 JSON（前 8 字节 = 头长度，小端 uint64）。失败返回 {}。"""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(8)
            if len(raw) < 8:
                return {}
            (n,) = struct.unpack("<Q", raw)
            if n <= 0 or n > MAX_HEADER:
                return {}
            head = fh.read(n)
        return json.loads(head.decode("utf-8")) or {}
    except Exception:
        return {}


def tag_frequency(path: str) -> dict[str, int]:
    """从头部取 `__metadata__.ss_tag_frequency`，摊平成 {tag: count}（兼容按数据集分层的嵌套）。"""
    head = read_safetensors_header(path)
    raw = (head.get("__metadata__") or {}).get("ss_tag_frequency")
    if raw is None:
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return {}
    out: dict[str, int] = {}
    if not isinstance(data, dict):
        return out

    def walk(node):
        for k, v in node.items():
            if isinstance(v, (int, float)):
                out[str(k)] = max(out.get(str(k), 0), int(v))
            elif isinstance(v, dict):
                walk(v)

    walk(data)
    return out


def display_name(path: str, meta: dict) -> str:
    civ = meta.get("civitai") or {}
    return (civ.get("name") or meta.get("modelspec.title") or meta.get("model_name")
            or os.path.basename(path)[: -len(".safetensors")])


def base_model(meta: dict) -> str:
    civ = meta.get("civitai") or {}
    return meta.get("base_model") or civ.get("baseModel") or ""


def trained_words(meta: dict) -> list[str]:
    """trainedWords 里常把好几个 tag 塞进一段，统一按逗号拆开去重。"""
    civ = meta.get("civitai") or {}
    flat: list[str] = []
    for w in civ.get("trainedWords") or []:
        for piece in str(w).split(","):
            p = piece.strip()
            if p and p not in flat:
                flat.append(p)
    return flat


def block_of(path: str, loras_root: str) -> str:
    stem = path[: -len(".safetensors")]
    meta = read_metadata(stem)
    civ = meta.get("civitai") or {}
    return "\n".join([
        SEP,
        "NAME : %s" % display_name(path, meta),
        "PATH : %s" % os.path.relpath(path, loras_root),
        "BASE : %s" % base_model(meta),
        "WORDS: %s" % ", ".join(trained_words(meta)),
        "TAGS : %s" % ", ".join(str(t) for t in civ.get("tags") or []),
        "",
    ])


# ---------- inspect ----------

def find_loras(loras_root: str) -> list[str]:
    return sorted(glob.glob(os.path.join(loras_root, "**", "*.safetensors"), recursive=True))


def inspect(loras_root: str, needle: str, top: int = 15) -> dict:
    hits = [p for p in find_loras(loras_root) if needle.lower() in p.lower()]
    if not hits:
        raise SystemExit(f"2: 在 {loras_root} 找不到名字含「{needle}」的 LoRA")
    if len(hits) > 1:
        raise SystemExit("2: 「%s」匹配到 %d 个，请给更长的子串：\n%s"
                         % (needle, len(hits), "\n".join("  " + h for h in hits[:10])))
    path = hits[0]
    stem = path[: -len(".safetensors")]
    meta = read_metadata(stem)
    freq = tag_frequency(path)
    ranked = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:top]
    return {
        "path": path,
        "name": display_name(path, meta),
        "base": base_model(meta),
        "bytes": os.path.getsize(path),
        "has_metadata_json": os.path.exists(stem + ".metadata.json"),
        "trained_words": trained_words(meta),
        "tag_frequency_total": len(freq),
        "tag_frequency_top": [{"tag": k, "count": v} for k, v in ranked],
    }


def print_inspect(res: dict) -> None:
    print(f"path      : {res['path']}")
    print(f"name      : {res['name']}")
    print(f"base      : {res['base'] or '(未知)'}")
    print(f"size      : {res['bytes'] / 1024 / 1024:.1f} MB")
    print(f"metadata  : {'有 .metadata.json' if res['has_metadata_json'] else '没有 .metadata.json'}")
    words = res["trained_words"]
    print(f"trainedWords: {', '.join(words) if words else '(空 —— 看下面的 ss_tag_frequency)'}")
    top = res["tag_frequency_top"]
    if not top:
        print("ss_tag_frequency: 没有（不是 Kohya 训练产物，或没写头部元数据）")
        return
    print(f"ss_tag_frequency: 共 {res['tag_frequency_total']} 个 tag，按频次前 {len(top)} ——")
    for row in top:
        print("  %6d  %s" % (row["count"], row["tag"]))
    if not words and top:
        print(f"\n建议触发词（频次最高的那个）：{top[0]['tag']}")


# ---------- selftest ----------

def _write_fake_lora(path: str, meta: dict) -> None:
    head = {"__metadata__": meta, "x": {"dtype": "F16", "shape": [2], "data_offsets": [0, 4]}}
    blob = json.dumps(head).encode("utf-8")
    with open(path, "wb") as fh:
        fh.write(struct.pack("<Q", len(blob)))
        fh.write(blob)
        fh.write(b"\x00\x00\x00\x00")


def selftest() -> int:
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        stem = os.path.join(d, "claret_flint_anima")
        _write_fake_lora(stem + ".safetensors", {
            "ss_tag_frequency": json.dumps({"1_claret": {"claret flint (zenless zone zero)": 199,
                                                         "red hair": 199, "1girl": 199,
                                                         "ponytail": 180}}),
            "ss_base_model_version": "anima_base_v1.0",
        })
        with open(stem + ".metadata.json", "w", encoding="utf-8") as fh:
            json.dump({"civitai": {"name": "Claret Flint", "baseModel": "anima_base_v1.0",
                                   "trainedWords": [], "tags": ["zenless zone zero"]}}, fh)

        res = inspect(d, "claret", top=4)
        assert res["name"] == "Claret Flint", res
        assert res["base"] == "anima_base_v1.0", res
        assert res["has_metadata_json"] is True
        assert res["trained_words"] == [], res
        tags = [(r["tag"], r["count"]) for r in res["tag_frequency_top"]]
        assert tags == [("1girl", 199), ("claret flint (zenless zone zero)", 199),
                        ("red hair", 199), ("ponytail", 180)], tags

        blk = block_of(stem + ".safetensors", d)
        assert "NAME : Claret Flint" in blk and "BASE : anima_base_v1.0" in blk, blk
        assert "TAGS : zenless zone zero" in blk and "WORDS: " in blk, blk

        try:
            inspect(d, "不存在的lora")
        except SystemExit as e:
            assert str(e).startswith("2:"), e
        else:
            raise AssertionError("没找到却没报错")
    print("selftest ok")
    return 0


# ---------- main ----------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="重建 LoRA 触发词缓存 / 单看一个 LoRA")
    ap.add_argument("--loras", default=DEFAULT_LORAS,
                    help=f"LoRA 目录（默认 {DEFAULT_LORAS}，可用 LORAS_DIR 覆盖）")
    ap.add_argument("--out", default=DEFAULT_OUT, help=f"缓存输出（默认 {DEFAULT_OUT}）")
    ap.add_argument("--inspect", metavar="NAME", help="按子串看单个 LoRA（不重建缓存）")
    ap.add_argument("--top", type=int, default=15, help="--inspect 显示的头部 tag 条数（默认 15）")
    ap.add_argument("--selftest", action="store_true", help="造假 safetensors 自测")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if not os.path.isdir(args.loras):
        print(f"!! LoRA 目录不存在：{args.loras}（用 --loras 或环境变量 LORAS_DIR 指定）", file=sys.stderr)
        return 2

    if args.inspect:
        try:
            res = inspect(args.loras, args.inspect, args.top)
        except SystemExit as e:
            print(f"!! {str(e).split(':', 1)[-1].strip()}", file=sys.stderr)
            return 2
        print_inspect(res)
        return 0

    files = find_loras(args.loras)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(block_of(p, args.loras) for p in files))
    n_words = sum(len(trained_words(read_metadata(p[: -len(".safetensors")]))) for p in files)
    print("LoRA %d 个 -> %s（%.1f KB，触发词 %d 条）"
          % (len(files), args.out, os.path.getsize(args.out) / 1024, n_words))
    return 0


if __name__ == "__main__":
    sys.exit(main())
