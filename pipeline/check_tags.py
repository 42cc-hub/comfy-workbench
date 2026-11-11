"""Check candidate danbooru tags for post counts via safebooru.org's DAPI.

Why safebooru.org: on 2026-09-19 danbooru.donmai.us and safebooru.donmai.us both
return 403 to this host, gelbooru needs a key, and rule34 needs auth. safebooru.org
is the one endpoint that answers.

Post count is the point, not existence: a tag with a few hundred posts (e.g.
`hopping`, 138) has a weak prior in training data and must not be relied on alone.
"""

import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

CANDIDATES = [
    # poses the storyboard depends on
    "hopping", "standing_on_one_leg", "crouching", "squatting", "walking_on_path",
    "walking", "running", "running_away", "looking_back", "from_behind",
    "turning_around", "kneeling",
    # props / action beats
    "shoelaces", "untied_shoelaces", "tying_shoelaces", "sneakers", "shoes",
    "mary_janes", "tying", "crouching",
    # restraint vocabulary (material-agnostic set from the project docs)
    "bound", "bound_arms", "bound_wrists", "bound_ankles", "bound_legs",
    "restrained", "ribbon", "shibari",
    # two-character / scene / expression
    "2girls", "yuri", "park", "tree", "blush", "sweatdrop", "embarrassed",
    "surprised", "grin", "evil_grin", "smug", "pout",
]

BASE = "https://safebooru.org/index.php"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "application/xml, text/xml, */*",
}

WEAK = 300
SOLID = 1000


def query(**params):
    params.update({"page": "dapi", "s": "tag", "q": "index"})
    url = BASE + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=45) as resp:
        return resp.read().decode("utf-8", "replace")


def parse(xml_text):
    root = ET.fromstring(xml_text)
    return [(t.get("name"), int(t.get("count"))) for t in root.findall("tag")]


def exact(tag):
    rows = parse(query(name=tag))
    return rows[0][1] if rows else None


def fuzzy(tag):
    rows = parse(query(name_pattern=f"%{tag}%", limit=6))
    return rows[:5]


def verdict(count):
    if count >= SOLID:
        return "solid"
    if count >= WEAK:
        return "ok"
    return "WEAK"


def main():
    global CANDIDATES
    if len(sys.argv) > 1:
        CANDIDATES = sys.argv[1:]
    seen = {}
    weak, missing = [], []
    for tag in CANDIDATES:
        if tag in seen:
            continue
        try:
            count = exact(tag)
        except Exception as exc:  # noqa: BLE001 - report and keep going
            print(f"{tag:22} ERROR {exc}")
            continue
        if count is not None:
            seen[tag] = count
            flag = verdict(count)
            if flag == "WEAK":
                weak.append(tag)
            print(f"{tag:22} {count:>8,}  {flag}")
        else:
            try:
                near = fuzzy(tag)
            except Exception:  # noqa: BLE001
                near = []
            missing.append(tag)
            print(f"{tag:22} {'--':>8}  MISSING  near={[f'{n}({c})' for n, c in near]}")
    print(f"\nweak (<{WEAK}): {weak}")
    print(f"missing: {missing}")


if __name__ == "__main__":
    sys.exit(main())
