#!/usr/bin/env python3
"""核对已发布的作品页（§⑨）：标题／说明／标签／AI 申报／年龄限制／公开范围。

为什么走 AJAX 而不是抓 HTML：作品页是 SPA，HTML 里没有成品的标签列表；
`ajax/illust/<id>` 返回结构化 JSON（title、tags、aiType、xRestrict、createDate）。
需要注意 **pixiv 会往 tags 里塞"翻译标签"**（例：藍硯(原神) 旁边多出一个 `lanyan`），
所以比对时把它标出来，别当成"多加了标签"。

用法：
    python check_artwork.py 150122627
    python check_artwork.py https://www.pixiv.net/artworks/150122627 --job <job.json>
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request

DEFAULT_PROXY = "http://127.0.0.1:6132"
AGE = {"0": "全年龄", "1": "R-18", "2": "R-18G"}
AI = {"0": "未申报/非AI", "1": "AI生成(部分)", "2": "AI生成"}


def fetch_json(url: str, proxy: str | None):
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
    op = urllib.request.build_opener(*handlers)
    op.addheaders = [("User-Agent", "Mozilla/5.0"), ("Referer", "https://www.pixiv.net/")]
    with op.open(url, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("artwork", help="作品 id 或 URL")
    ap.add_argument("--job", help="对照这份 job.json，列出差异")
    ap.add_argument("--proxy", default=DEFAULT_PROXY, help="留空字符串则不走代理")
    a = ap.parse_args()
    m = re.search(r"(\d{6,})", a.artwork)
    if not m:
        raise SystemExit("看不懂的作品标识：" + a.artwork)
    iid = m.group(1)
    j = fetch_json("https://www.pixiv.net/ajax/illust/%s" % iid, a.proxy or None)
    b = j.get("body") or {}
    if not b:
        print("拿不到 body：", json.dumps(j)[:300])
        return 1
    desc = (b.get("description") or "").replace("<br />", "\n")
    print("id      :", b.get("id"))
    print("title   : %s   (%d 字)" % (b.get("title"), len(b.get("title") or "")))
    print("age     : xRestrict=%s -> %s" % (b.get("xRestrict"), AGE.get(str(b.get("xRestrict")), "?")))
    print("AI      : aiType=%s -> %s" % (b.get("aiType"), AI.get(str(b.get("aiType")), "?")))
    print("date    : %s (UTC) / %s (JST)" % (b.get("createDate"), b.get("createDate")))
    print("desc    : %d 字" % len(desc))
    for line in desc.splitlines():
        print("          | " + line)
    tags = (b.get("tags") or {}).get("tags", [])
    print("tags    : %d 个" % len(tags))
    for t in tags:
        extra = {k: v for k, v in t.items() if k not in ("tag",)}
        print("          - %-22s %s" % (t.get("tag"), extra if extra else ""))

    if a.job:
        job = json.load(open(a.job, encoding="utf-8"))
        want = list(job["tags"]["recommended"]) + list(job["tags"]["custom"])
        have = [t["tag"] for t in tags]
        miss = [t for t in want if t not in have]
        extra = [t for t in have if t not in want]
        print("-- 与 job.json 比对 --")
        print("  期望 %d 个：%s" % (len(want), want))
        print("  缺失    ：%s" % (miss or "无"))
        print("  多发    ：%s  ← 多为 pixiv 自动加的翻译标签" % (extra or "无"))
        wt = job.get("title", "")
        print("  标题一致：%s" % ("是" if wt == b.get("title") else "否（job=%r 页面=%r）" % (wt, b.get("title"))))
        wd = ''
        if job.get('descriptionFile'):
            dp = job['descriptionFile']
            if not os.path.isabs(dp):
                dp = os.path.join(os.path.dirname(os.path.abspath(a.job)), dp)
            wd = open(dp, encoding='utf-8').read()
        same = wd.strip().replace("\n", "") == desc.strip().replace("\n", "")
        print("  说明一致：%s" % ("是" if same else "否（job %d 字 / 页面 %d 字）" % (len(wd), len(desc))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
