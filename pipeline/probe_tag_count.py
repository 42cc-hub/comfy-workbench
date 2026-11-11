#!/usr/bin/env python3
"""查 pixiv 标签作品数（tags.md §规则：角色/题材 tag 取"热"的那个）。

用法：python probe_tag_count.py フリーナ "フリーナ(原神)" 胡桃 "胡桃(原神)"
"""
import json
import sys
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def count(tag):
    url = ("https://www.pixiv.net/ajax/search/artworks/"
           + urllib.parse.quote(tag) + "?s_mode=s_tag&p=1")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://www.pixiv.net/"})
    with urllib.request.urlopen(req, timeout=40) as r:
        d = json.loads(r.read().decode("utf-8"))
    return d.get("body", {}).get("illustManga", {}).get("total")


if __name__ == "__main__":
    for t in sys.argv[1:]:
        try:
            print("%-24s %s" % (t, count(t)))
        except Exception as e:
            print("%-24s ERROR %s" % (t, e))
