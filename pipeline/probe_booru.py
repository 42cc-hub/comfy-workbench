"""Find a reachable booru tag API.

safebooru.donmai.us returned 403 on 2026-09-19 even though the project docs
recorded it as usable on 2026-09-17, so the endpoint is probed rather than assumed.
"""

import json
import urllib.parse
import urllib.request

TAG = "hopping"

ENDPOINTS = [
    ("danbooru", "https://danbooru.donmai.us/tags.json?search[name_matches]=" + TAG),
    ("safebooru.donmai.us (full headers)",
     "https://safebooru.donmai.us/tags.json?" + urllib.parse.urlencode(
         {"search[name_matches]": TAG, "search[limit]": 5})),
    ("safebooru.org dapi",
     "https://safebooru.org/index.php?page=dapi&s=tag&q=index&name=" + TAG),
    ("gelbooru dapi",
     "https://gelbooru.com/index.php?page=dapi&s=tag&q=index&name=" + TAG),
    ("rule34 dapi",
     "https://api.rule34.xxx/index.php?page=dapi&s=tag&q=index&name=" + TAG),
]

BROWSER = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/xml, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://safebooru.donmai.us/",
    "Sec-Fetch-Mode": "cors",
}


def main():
    for name, url in ENDPOINTS:
        try:
            req = urllib.request.Request(url, headers=BROWSER)
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read(400).decode("utf-8", "replace")
            print(f"{name:32} OK  {resp.status}  {body[:160]!r}")
        except Exception as exc:  # noqa: BLE001 - probe result is the output
            print(f"{name:32} FAIL {exc}")


if __name__ == "__main__":
    main()
