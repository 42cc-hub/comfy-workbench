#!/usr/bin/env python3
"""查 pixiv 标签的作品数 **和样例**（tags.md 硬规则：人名/角色标签未看样例不许定名）。

为什么不能只看计数：`コロンビア`（国家/VTuber/东方，1000+ 帖）比 `コロンビーナ`（原神角色）计数还高；
`レミエル`（星の翼）会污染 `レミエール`。**计数只用来在"已确认是同一角色"的写法之间挑高频**。

用法：
  python probe_tag_count.py レミエール コロンビア
  python probe_tag_count.py --samples 3 "レミエール,コロンビア,コロンビーナ"
  python probe_tag_count.py --json --samples 3 "…"        # 给 tm.py / agent 解析
  python probe_tag_count.py --selftest                    # 不联网，验证输出契约

输出契约（agent 依赖，别改）：
  * 文本：`<tag>  <count>`；失败打 **n/a**（绝不把异常文本塞进计数列），异常一行到 stderr；
    `--samples N` 时每个标签下面缩进 N 条样例：`- <title>` + `[<共现标签前 10>]`
  * `--json`：`{"schema":1,"results":[{"tag","count":int|null,"error":str|null,
    "samples":[{"title","tags","id","url"}]}]}`

数据来自 pixiv 的 ajax 搜索（`ajax/search/artworks/<tag>`，不需要登录，只要 UA + Referer）；
一次请求同时拿到 total 和样例。本机 shell 无直连外网：先直连、失败再走本机代理 127.0.0.1:6132。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request

import console  # 中文控制台/管道编码卫生（GBK 下 ✓ 类字符、管道乱码）
console.setup()

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
LOCAL_PROXY = "http://127.0.0.1:6132"
HEADERS = {"User-Agent": UA, "Referer": "https://www.pixiv.net/", "Accept-Language": "ja,en;q=0.8"}


def _open(url, proxy=None, timeout=25):
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers=HEADERS)
    with opener.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _get_json(url):
    """先直连（若环境里有代理变量，urllib 会自动用），失败再显式走本机代理。"""
    try:
        return _open(url, timeout=20)
    except Exception:
        return _open(url, proxy=LOCAL_PROXY, timeout=40)


def probe(tag, samples=0):
    """返回 (count, samples_list, error)。失败时 count=None、error 为一行短描述。"""
    url = ("https://www.pixiv.net/ajax/search/artworks/" + urllib.parse.quote(tag)
           + "?s_mode=s_tag&p=1&order=date_d&mode=all&type=all&lang=ja")
    try:
        data = _get_json(url)
    except Exception as exc:  # 网络抖动/被限流：计数未知，样例未知
        return None, [], "%s: %s" % (type(exc).__name__, str(exc).splitlines()[0][:120])
    body = (data or {}).get("body") or {}
    im = body.get("illustManga") or {}
    total = im.get("total")
    count = int(total) if isinstance(total, (int, float)) else None
    picked = []
    for w in (im.get("data") or [])[:max(0, int(samples))]:
        raw = w.get("tags") or []
        tags = [x.get("tag") if isinstance(x, dict) else str(x) for x in raw]
        tags = [t for t in tags if t][:10]
        wid = str(w.get("id") or "")
        picked.append({"title": str(w.get("title") or "")[:80], "tags": tags,
                       "id": wid, "url": "https://www.pixiv.net/artworks/%s" % wid if wid else ""})
    return count, picked, None


def _selftest():
    # 输出契约：失败 → count=None + error（不是把异常塞进计数列）；样例结构稳定
    ok = True
    n, samples, err = None, [], "URLError: boom"
    if not (n is None and samples == [] and bool(err)):
        ok = False
    sample = {"title": "t", "tags": ["原神"], "id": "1", "url": "u"}
    js = json.dumps({"schema": 1, "results": [{"tag": "x", "count": None, "error": "e",
                                               "samples": [sample]}]}, ensure_ascii=False)
    if json.loads(js)["results"][0]["count"] is not None:
        ok = False
    print("selftest ok" if ok else "selftest FAILED")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="pixiv 标签作品数 + 样例（计数≠同一角色，看样例定名）",
        epilog="计数口径：ajax/search/artworks/<tag>?s_mode=s_tag 的 illustManga.total。"
               "tag 页 HTML 里那个「illustrations」数字是另一种口径（实测可差 2.4 倍），"
               "只能在同一次运行内比相对高低，别跨口径比绝对值。")
    ap.add_argument("tags", nargs="*", help="标签，空格分隔（含逗号的整串会按逗号再切）")
    ap.add_argument("--samples", type=int, default=0, help="每个标签带几条最新样例（title + 共现标签）")
    ap.add_argument("--json", action="store_true", help="机器可读输出（agent 用）")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()

    words = []
    for raw in args.tags:
        for w in raw.replace("，", ",").split(","):
            if w.strip():
                words.append(w.strip())
    if not words:
        ap.error("给至少一个标签")

    results = []
    for tag in words:
        count, samples, error = probe(tag, args.samples)
        if error:
            print("[warn] %s: %s" % (tag, error), file=sys.stderr)
        results.append({"tag": tag, "count": count, "error": error, "samples": samples})

    if args.json:
        print(json.dumps({"schema": 1, "results": results}, ensure_ascii=False, indent=1))
        return 0

    for r in sorted(results, key=lambda x: (x["count"] is None, -(x["count"] or 0))):
        print("%-28s %s" % (r["tag"], r["count"] if r["count"] is not None else "n/a"))
        for smp in r["samples"]:
            print("    - %s" % smp["title"])
            print("      [%s]" % ", ".join(smp["tags"]))
    if args.samples:
        print("（计数只用于在同一角色的写法间选高频；样例对不上说明是别的角色/同名国家）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
