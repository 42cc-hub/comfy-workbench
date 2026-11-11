#!/usr/bin/env python3
"""投稿三件事：**预检** / **起桥** / **回填**，回填是发布记录的**唯一写者**。

为什么要它：以前每次发布都是临时敲命令 —— 预检查什么、桥起在哪个端口、投完改哪个字段，
全靠当期记忆。这里把它们固定成三个动作。

**唯一写者（2026-11-10 合并，用户点头的 T2）**：`record` 一次同时回填三处，状态真相只有一处：
  1. `status.json`（经 `status_lib.save`，带 `.bak`）：组 `status=published` + artwork_ids/urls/
     published_at + `log[]`；**所有组都 published 时才把期状态改成 `published`**（部分发布保持原状态，
     用户 2026-10-13 定的）；
  2. `job.json`：`published_ids / published_urls / published_at`（桥与 GUI 读这里）；
  3. `final.json`：`groups[].artwork_ids/urls/published_at` 与 `finals[].artwork_ids`（定稿资产关联）。
`task.json` **一个字段都不写**——它是 workbench 注册元数据，不是状态（tm.py 以前写它，已停）。

    python publish.py check  <job.json>                      # 只预检，不起桥（随时可跑）
    python publish.py start  <job.json> [--port 8790]        # 预检通过 → 起桥（前台；agent 应放后台作业）
    python publish.py record <task_dir> <group> <artwork> [--url URLS] [--json]
    #   artwork 可写 "151623478" / "111,222" / URL；--url 逗号分隔按序配对，缺省按 id 派生
    python publish.py record --selftest                      # 造临时任务目录跑全流程自测

预检项（任一不过就拒绝起桥）：
  1. `job.json` 可解析、`submit` 为 false（最后一下永远由人点）；
  2. `files[]` 每一张都能**按与桥同一口径**解析到磁盘（认 `imgDir`）；
  3. 标签数 ≤ `tag_budget - 1`（pixiv 的 R-18 自动占一格）。

**没有闸门这一项**：用户 2026-10-06 定 —— 发布的东西都是人亲眼看过的，投稿前不需要再审；
WD14 闸门只约束 **agent 自己看不看**（见 STANDARD §7）。
退出码：0 正常；1 预检/回填失败（找不到组、解析不出 id 等）。
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import status_lib as sl  # noqa: E402

BRIDGE = os.path.join(HERE, "pixiv_upload_bridge.py")
USERSCRIPT = os.path.join(HERE, "pixiv_uploader.user.js")
DEFAULT_PORT = 8790


# ---------------------------------------------------------------- 基础

def load_job(job_path):
    with open(job_path, encoding="utf-8") as fh:
        return json.load(fh)


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def write_json(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S+08:00")


# ---------------------------------------------------------------- 预检

def preflight(job_path):
    """返回 (ok, lines)。任何一条不过 ok=False。"""
    lines, ok = [], True
    jobd = os.path.dirname(os.path.abspath(job_path))
    task = sl.load(jobd)
    # 任务根用来取 standards（job 可能在 uploads_job/g1/ 下）
    root = jobd
    for _ in range(4):
        if os.path.isfile(os.path.join(root, "status.json")):
            break
        root = os.path.dirname(root)
    task = sl.load(root)
    std = task.get("standards") or sl.DEFAULT_STANDARDS
    budget = int(std.get("tag_budget", 10))

    try:
        job = load_job(job_path)
    except Exception as e:
        return False, ["job.json 解析失败：%s" % e]

    lines.append("job id    : %s" % job.get("id"))
    lines.append("title     : %s" % job.get("title"))

    if job.get("submit") is not False:
        ok = False
        lines.append("✗ submit 不是 false（最后一下必须由人点）")
    else:
        lines.append("✓ submit=false")

    files = job.get("files") or []
    miss = [f.get("filename") or f.get("name") for f in files
            if not sl.resolve_for_job(jobd, f.get("filename") or f.get("name"), job.get("imgDir"))]
    if miss:
        ok = False
        lines.append("✗ 有 %d 张图解析不到：%s" % (len(miss), ", ".join(miss)))
    else:
        lines.append("✓ %d 张图全部可解析（同桥口径）" % len(files))

    tags = job.get("tags") or {}
    n = len(tags.get("recommended") or []) + len(tags.get("custom") or [])
    if n > budget - 1:
        ok = False
        lines.append("✗ 标签 %d 个 > 上限 %d（pixiv 的 R-18 还要占一格）" % (n, budget - 1))
    else:
        lines.append("✓ 标签 %d 个（+ 自动 R-18 = %d/%d）" % (n, n + 1, budget))

    note = job.get("note") or ""
    if "BLOCK" in note and "未目视" not in note and "未看" not in note:
        # 只交代"谁看过什么"，不是发布检查项（用户 2026-10-06：发布的东西都是人看过的）
        lines.append("· 该组 note 提到 BLOCK 图 —— 记得写清 agent 未目视，方便以后追溯")

    if job.get("imgDir"):
        lines.append("· imgDir = %s（桥会优先在这里找图）" % job["imgDir"])
    return ok, lines


# ---------------------------------------------------------------- 回填

def find_group(st, name):
    """按 label（g1）/ job 目录名 / job 相对路径 / key / job id 认组 —— 三种写法都要能用。"""
    name = str(name or "").strip()
    for g in st.get("groups") or []:
        job = str(g.get("job") or "")
        cands = {
            str(g.get("label") or ""),
            os.path.basename(os.path.dirname(job)),
            os.path.dirname(job).replace("\\", "/"),
            str(g.get("key") or ""),
            str(g.get("id") or ""),
        }
        if name in cands:
            return g
    return None


def parse_pairs(artwork, urls_raw):
    """'111,222' / URL / '--url u1,u2' → [(id, url)]，url 缺省按 id 派生。"""
    ids = []
    for tok in str(artwork or "").replace("，", ",").split(","):
        ids.extend(sl.extract_ids(tok.strip()))   # extract_ids 认单个 id 或 URL，不认带逗号的整串
    urls = [x.strip() for x in str(urls_raw or "").replace("，", ",").split(",") if x.strip()]
    if len(urls) > len(ids):
        raise SystemExit("--url 给了 %d 个，但只有 %d 个 id" % (len(urls), len(ids)))
    pairs = []
    for pos, aid in enumerate(ids):
        url = urls[pos] if pos < len(urls) else "https://www.pixiv.net/artworks/%s" % aid
        pairs.append((aid, url))
    return pairs


def _union(seq, extra):
    """保序去重追加（record 重复跑必须幂等）。"""
    out = list(seq or [])
    for x in extra:
        if x not in out:
            out.append(x)
    return out


def record(task_dir, group, artwork, urls_raw=None, quiet=False):
    """回填一处投递：status.json（真相）+ job.json + final.json；task.json 不碰。"""
    task_dir = os.path.abspath(task_dir)
    if not os.path.isfile(os.path.join(task_dir, "status.json")):
        raise SystemExit("不是任务目录（缺 status.json）：%s" % task_dir)
    pairs = parse_pairs(artwork, urls_raw)
    if not pairs:
        raise SystemExit("解析不出作品 id：%r" % artwork)
    ids = [a for a, _ in pairs]
    url_of = dict(pairs)

    st = sl.from_disk(task_dir, sl.load(task_dir))
    g = find_group(st, group)
    if g is None:
        have = ", ".join(str(x.get("label")) for x in st.get("groups") or [])
        raise SystemExit("找不到组 %s；本期有：%s" % (group, have or "（没有 job.json）"))

    old_ids = list(g.get("artwork_ids") or [])
    new_ids = _union(old_ids, ids)
    changed = new_ids != old_ids
    urls = [url_of.get(i) or "https://www.pixiv.net/artworks/%s" % i for i in new_ids]
    stamp = now_iso()

    # 1) status.json（唯一状态真相；save 自带 .bak）
    g["artwork_ids"] = new_ids
    g["urls"] = urls
    g["status"] = "published"
    g["published_at"] = stamp
    g["published_src"] = "publish.py record"
    if changed:
        st.setdefault("log", []).append({"t": stamp, "event": "published",
                                         "group": g.get("label"), "ids": ids})
    all_pub = bool(st.get("groups")) and all(x.get("status") == "published" for x in st["groups"])
    if all_pub:
        st["status"] = "published"
    sl.save(task_dir, st)

    # 2) job.json：投稿证据（桥/GUI/预检读这里）
    job_rel = g.get("job") or ""
    if job_rel:
        job_path = os.path.join(task_dir, job_rel)
        job = read_json(job_path, {}) or {}
        if job:
            job["published_ids"] = _union(job.get("published_ids"), new_ids)
            job["published_urls"] = _union(job.get("published_urls"), urls)
            job["published_at"] = stamp
            write_json(job_path, job)

    # 3) final.json：定稿资产 ↔ 作品 id
    fin_path = os.path.join(task_dir, "final.json")
    fin = read_json(fin_path, None)
    if isinstance(fin, dict):
        gid = g.get("id")
        for fg in (fin.get("groups") or {}).values() if isinstance(fin.get("groups"), dict) else []:
            if fg.get("id") in (gid, g.get("label"), group) or fg.get("label") == g.get("label"):
                fg["artwork_ids"] = _union(fg.get("artwork_ids"), new_ids)
                fg["urls"] = _union(fg.get("urls"), urls)
                fg["published_at"] = stamp
        for f in fin.get("finals") or []:
            f["artwork_ids"] = _union(f.get("artwork_ids"), new_ids)
        write_json(fin_path, fin)

    return {"task": os.path.basename(task_dir), "group": g.get("label"), "ids": new_ids,
            "urls": urls, "added": ids if changed else [], "period_status": st.get("status"),
            "files": {"status.json": os.path.join(task_dir, "status.json"),
                      "job.json": os.path.join(task_dir, job_rel) if job_rel else "",
                      "final.json": fin_path if isinstance(fin, dict) else ""}}


# ---------------------------------------------------------------- 自测

def selftest():
    """造临时任务目录跑全流程：三处回填、部分发布保持、全发完转 published、幂等、task.json 不变。"""
    import hashlib

    def md5(path):
        with open(path, "rb") as fh:
            return hashlib.md5(fh.read()).hexdigest()

    with tempfile.TemporaryDirectory() as d:
        task = os.path.join(d, "t_selftest")
        os.makedirs(os.path.join(task, "publish", "g1"))
        os.makedirs(os.path.join(task, "publish", "g2"))
        write_json(os.path.join(task, "status.json"),
                   {"schema": 3, "task": "t_selftest", "status": "ready", "groups": [], "log": []})
        write_json(os.path.join(task, "task.json"), {"id": "t_selftest", "status": "producing"})
        for gn in ("g1", "g2"):
            write_json(os.path.join(task, "publish", gn, "job.json"),
                       {"id": "t_selftest-%s-v1" % gn, "title": gn, "files": [{"name": "x.png"}],
                        "submit": False, "published_ids": []})
        write_json(os.path.join(task, "final.json"),
                   {"schema": 1, "task": "t_selftest",
                    "groups": {"g1": {"id": "t_selftest-g1-v1", "artwork_ids": []}},
                    "finals": [{"asset": "P01", "artwork_ids": []}]})
        tj_md5 = md5(os.path.join(task, "task.json"))

        # ① 记录 g1 → 三处回填；g2 未发 ⇒ 期状态保持 ready
        r1 = record(task, "g1", "111")
        assert r1["ids"] == ["111"], r1
        st = read_json(os.path.join(task, "status.json"))
        assert st["status"] == "ready", st
        g1 = [g for g in st["groups"] if g["label"] == "g1"][0]
        assert g1["status"] == "published" and g1["artwork_ids"] == ["111"], g1
        assert len([x for x in st["log"] if x.get("event") == "published"]) == 1, st["log"]
        job1 = read_json(os.path.join(task, "publish", "g1", "job.json"))
        assert job1["published_ids"] == ["111"] and job1["published_urls"], job1
        fin = read_json(os.path.join(task, "final.json"))
        assert fin["groups"]["g1"]["artwork_ids"] == ["111"], fin
        assert fin["finals"][0]["artwork_ids"] == ["111"], fin

        # ② 重复记录同一 id ⇒ 幂等（不重复、不新增日志）
        record(task, "g1", "111")
        st2 = read_json(os.path.join(task, "status.json"))
        g1b = [g for g in st2["groups"] if g["label"] == "g1"][0]
        assert g1b["artwork_ids"] == ["111"], g1b
        assert len([x for x in st2["log"] if x.get("event") == "published"]) == 1, st2["log"]

        # ③ 多 id + url 配对；组名用目录名 g2 也能认
        r3 = record(task, "g2", "222,333", "https://www.pixiv.net/artworks/222,https://www.pixiv.net/artworks/333")
        assert r3["ids"] == ["222", "333"], r3
        st3 = read_json(os.path.join(task, "status.json"))
        assert st3["status"] == "published", st3     # 两组都发完 ⇒ 期 published
        g2 = [g for g in st3["groups"] if g["label"] == "g2"][0]
        assert g2["urls"] == ["https://www.pixiv.net/artworks/222",
                             "https://www.pixiv.net/artworks/333"], g2

        # ④ 组名三种写法：label / job 相对路径 / 目录名
        assert find_group(sl.from_disk(task, sl.load(task)), "g1") is not None
        assert find_group(sl.from_disk(task, sl.load(task)), "publish/g1") is not None
        assert find_group(sl.from_disk(task, sl.load(task)), "t_selftest-g1-v1") is not None

        # ⑤ task.json 一个字都不能变
        assert md5(os.path.join(task, "task.json")) == tj_md5

        # ⑥ 不存在的组 → 明确报错
        try:
            record(task, "g9", "999")
        except SystemExit as e:
            assert "找不到组" in str(e), e
        else:
            raise AssertionError("不存在的组没有报错")
    print("selftest ok")
    return 0


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")

    p1 = sub.add_parser("check"); p1.add_argument("job")
    p2 = sub.add_parser("start"); p2.add_argument("job"); p2.add_argument("--port", type=int, default=DEFAULT_PORT)
    p3 = sub.add_parser("record"); p3.add_argument("task", nargs="?")
    p3.add_argument("group", nargs="?"); p3.add_argument("artwork", nargs="?")
    p3.add_argument("--url", help="逗号分隔，按序与 id 配对")
    p3.add_argument("--json", action="store_true")
    p3.add_argument("--selftest", action="store_true")
    a = ap.parse_args()

    if a.cmd == "record" and a.selftest:
        return selftest()
    if not a.cmd:
        ap.error("需要子命令：check / start / record")

    if a.cmd == "check":
        ok, lines = preflight(a.job)
        print("\n".join(lines))
        print("\n=== %s ===" % ("预检通过" if ok else "预检不通过"))
        return 0 if ok else 1

    if a.cmd == "start":
        ok, lines = preflight(a.job)
        print("\n".join(lines))
        if not ok:
            print("\n=== 预检不通过，拒绝起桥 ===")
            return 1
        print("\n=== 预检通过，起桥在 http://127.0.0.1:%d ===" % a.port)
        print("请人到 pixiv 插画投稿页点 **Tampermonkey 角标**，核对后自己点「投稿」；")
        print("投完回来跑：python publish.py record <task_dir> <group> <作品URL>")
        return subprocess.call([sys.executable, "-X", "utf8", BRIDGE, "--job", a.job, "--port", str(a.port)])

    # record
    if not (a.task and a.group and a.artwork):
        ap.error("record 需要 <task_dir> <group> <artwork>")
    try:
        res = record(a.task, a.group, a.artwork, a.url)
    except SystemExit as e:
        print(str(e), file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    print("已回填 %s / %s → %s（status.json + job.json + final.json；期状态 %s）"
          % (res["task"], res["group"], ",".join(res["ids"]), res["period_status"]))
    if res["added"]:
        print("  新增：%s" % ",".join(res["added"]))
    else:
        print("  （没有新增 id：这条记录之前就记过）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
