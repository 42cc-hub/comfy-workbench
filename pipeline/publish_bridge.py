#!/usr/bin/env python3
"""投稿桥的一次性起停：`start` 起桥并自检 → 人投完 → `stop` 收掉（2026-11-10 收编）。

为什么需要：每期投稿都在手写同一段「起桥 → curl /ping /job /file → 投完 record → 杀进程」。
`bridge_selftest.py` 是 imgDir 补丁的**专用**测试（还用真实期目录），不是通用起停器。
本工具把生命周期收成一个可重复执行的入口，GUI 与 agent 共用。

边界：
  · 只**起停进程 + 自检 HTTP**，不点投稿、不写 `job.json`、不记作品 id；
    投稿结果仍走 `tm.py publish record`（人确认 id 后）。
  · 桥本身只监听 127.0.0.1；进程状态记在 `<task_manage>/.state/bridge-<port>.json`。

用法：
    python publish_bridge.py start --job <job.json> [--port 8790]   # 起桥 + 自检（ping/job/file/userscript）
    python publish_bridge.py status [--port 8790]                   # 在不在跑、什么 job、pid
    python publish_bridge.py stop   [--port 8790]                   # 停止并确认端口已释放
    python publish_bridge.py start --job <job.json> --json          # 给 GUI/脚本读的机器可读结果
    python publish_bridge.py --selftest                             # 造临时 job 自测起停全流程

起桥后的标准动作（agent 侧）：
  1. 把 `http://127.0.0.1:<port>/job` 的内容核对一遍（我们的基线是先 `tm.py publish check`）；
  2. 用户打开 pixiv 投稿页，Tampermonkey 角标应显示脚本版本；
  3. 用户点完投稿/回报 id；`tm.py publish record <task> <group> <id> --url ...`；
  4. `python publish_bridge.py stop`。
退出码：0 正常；2 参数/环境问题（job 不存在、端口被占、桥没起来）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BRIDGE = os.path.join(HERE, "pixiv_upload_bridge.py")
STATE_DIR = os.path.join(ROOT, ".state")
DEFAULT_PORT = 8790
PING_BODY = "dsh-pixiv-bridge"
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


# ---------- helpers ----------

def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def wait_disabled(port: int, timeout: float = 8.0) -> bool:
    """等端口关闭：返回 True = 已释放。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not port_in_use(port):
            return True
        time.sleep(0.2)
    return False


def _get(port: int, path: str, timeout: float = 10.0) -> bytes:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
        return r.read()


def state_path(port: int) -> str:
    return os.path.join(STATE_DIR, f"bridge-{port}.json")


def read_state(port: int) -> dict:
    try:
        with open(state_path(port), encoding="utf-8") as fh:
            return json.load(fh) or {}
    except Exception:
        return {}


def write_state(port: int, data: dict) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(state_path(port), "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def userscript_version(text: str) -> str:
    for line in text.splitlines():
        if "@version" in line:
            return line.split("@version", 1)[1].strip()
    return "?"


# ---------- start / status / stop ----------

def start(job: str, port: int = DEFAULT_PORT, wait_s: float = 16.0) -> dict:
    job = os.path.abspath(job)
    if not os.path.isfile(job):
        raise SystemExit(f"2: job.json 不存在：{job}")
    if port_in_use(port):
        st = read_state(port)
        raise SystemExit(f"2: 端口 {port} 已被占用"
                         + (f"（记录里的 pid={st.get('pid')}，先 `stop --port {port}`）" if st else "，换 --port 或先停掉旧进程"))

    log = os.path.join(STATE_DIR, f"bridge-{port}.out.log")
    os.makedirs(STATE_DIR, exist_ok=True)
    fh = open(log, "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-X", "utf8", BRIDGE, "--job", job, "--port", str(port)],
                            cwd=HERE, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            creationflags=DETACHED, close_fds=True)
    t0 = time.time()
    up = False
    while time.time() - t0 < wait_s:
        try:
            if _get(port, "/ping", timeout=2).decode() == PING_BODY:
                up = True
                break
        except Exception:
            time.sleep(0.3)
    if not up:
        proc.kill()
        fh.close()
        raise SystemExit(f"2: 桥没起来（看日志 {log}）")

    res: dict = {"port": port, "pid": proc.pid, "job": job, "log": log, "checks": {}}
    res["checks"]["ping"] = PING_BODY
    jobdata = json.loads(_get(port, "/job"))
    res["checks"]["job"] = {"id": jobdata.get("id"), "title": jobdata.get("title"),
                            "files": len(jobdata.get("files") or []),
                            "imgDir": jobdata.get("imgDir"), "submit": jobdata.get("submit")}
    files = jobdata.get("files") or []
    if files:
        name = files[0].get("name")
        local = os.path.join(os.path.dirname(job), name)
        got = _get(port, "/file?name=" + urllib.request.quote(name), timeout=30)
        ok = os.path.isfile(local) and sha256(local) == hashlib.sha256(got).hexdigest()
        res["checks"]["file"] = {"name": name, "bytes": len(got), "sha_match": ok,
                                 "local": local if os.path.isfile(local) else None}
    us = _get(port, "/userscript").decode("utf-8", "replace")
    res["checks"]["userscript"] = {"version": userscript_version(us), "bytes": len(us.encode()), "has_headers": "==UserScript==" in us}

    write_state(port, {"pid": proc.pid, "job": job, "port": port, "log": log,
                       "started_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    fh.close()
    return res


def status(port: int = DEFAULT_PORT) -> dict:
    st = read_state(port)
    out: dict = {"port": port, "running": False, "state": st or None}
    try:
        out["ping"] = _get(port, "/ping", timeout=2).decode()
        out["running"] = out["ping"] == PING_BODY
    except Exception as e:
        out["error"] = str(e)
        return out
    try:
        jobdata = json.loads(_get(port, "/job", timeout=5))
        out["job"] = {"id": jobdata.get("id"), "title": jobdata.get("title"),
                      "files": len(jobdata.get("files") or []), "imgDir": jobdata.get("imgDir"),
                      "submit": jobdata.get("submit")}
    except Exception as e:
        out["job_error"] = str(e)
    if st and st.get("pid") and not port_in_use(port):
        out["stale_state"] = True
    return out


def stop(port: int = DEFAULT_PORT) -> dict:
    st = read_state(port)
    pid = st.get("pid")
    out: dict = {"port": port, "pid": pid, "stopped": False}
    if not pid:
        out["note"] = "没有 pid 记录（可能不是本工具起的桥）"
        out["port_released"] = not port_in_use(port)
        return out
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True)
        else:
            os.kill(pid, 15)
    except Exception as e:
        out["kill_error"] = str(e)
    out["stopped"] = wait_disabled(port)
    out["port_released"] = not port_in_use(port)
    if out["stopped"]:
        try:
            os.remove(state_path(port))
        except OSError:
            pass
    return out


# ---------- selftest ----------

def selftest() -> int:
    """造一个临时 job + 小图，跑「起桥 → 四个自检 → 停桥」全流程，不碰任何任务目录。"""
    import tempfile

    from PIL import Image

    with socket.socket() as s:                      # 抢一个空闲端口再放掉
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with tempfile.TemporaryDirectory() as d:
        Image.new("RGB", (16, 12), (30, 90, 200)).save(os.path.join(d, "x.png"))
        job = {"id": "bridge-lifecycle-selftest", "title": "起停自测（不投稿）",
               "files": [{"name": "x.png", "filename": "x.png"}], "submit": False}
        jp = os.path.join(d, "job.json")
        with open(jp, "w", encoding="utf-8") as fh:
            json.dump(job, fh, ensure_ascii=False, indent=2)

        res = start(jp, port)
        try:
            assert res["checks"]["ping"] == PING_BODY
            assert res["checks"]["job"]["id"] == job["id"], res
            assert res["checks"]["file"]["sha_match"] is True, res
            assert res["checks"]["userscript"]["has_headers"] is True, res
            assert res["checks"]["userscript"]["version"] != "?", res

            st = status(port)
            assert st["running"] is True and st["job"]["id"] == job["id"], st

            # 同端口再起必须被拒（避免两个桥抢一个端口）
            try:
                start(jp, port)
            except SystemExit as e:
                assert str(e).startswith("2:"), e
            else:
                raise AssertionError("端口被占时没有报错")
        finally:
            out = stop(port)
        assert out["stopped"] is True and out["port_released"] is True, out
        assert port_in_use(port) is False
        assert status(port)["running"] is False
        assert not os.path.exists(state_path(port))
    print("selftest ok")
    return 0


# ---------- main ----------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="投稿桥一次性起停（start/status/stop）")
    ap.add_argument("action", nargs="?", choices=("start", "status", "stop"), help="要做什么")
    ap.add_argument("--job", help="job.json 路径（start 必填）")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"端口（默认 {DEFAULT_PORT}）")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    ap.add_argument("--selftest", action="store_true", help="造临时 job 自测起停全流程")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if not args.action:
        ap.error("需要 action：start / status / stop（或用 --selftest）")

    try:
        if args.action == "start":
            if not args.job:
                ap.error("start 需要 --job <job.json>")
            res = start(args.job, args.port)
        elif args.action == "status":
            res = status(args.port)
        else:
            res = stop(args.port)
    except SystemExit as e:
        print(f"{e}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0

    if args.action == "start":
        print(f"桥已就绪  http://127.0.0.1:{res['port']}  pid={res['pid']}")
        print(f"  job     : {res['job']}")
        j = res["checks"]["job"]
        print(f"  /job    : id={j['id']}  files={j['files']}  imgDir={j['imgDir']}  submit={j['submit']}")
        f = res["checks"].get("file") or {}
        print(f"  /file   : {f.get('name')} {f.get('bytes')} 字节  sha 一致={f.get('sha_match')}")
        u = res["checks"]["userscript"]
        print(f"  /userscript: v{u['version']}（页面角标应显示同一版本）")
        print(f"  job 日志: {res['job']}.log  进程日志: {res['log']}")
        print("  ↳ 用户投完并给出作品 id 后：tm.py publish record ... 然后 python publish_bridge.py stop")
    elif args.action == "status":
        if not res["running"]:
            print(f"桥没在跑（端口 {res['port']}）" + ("；stale 状态文件" if res.get("state") else ""))
            return 0
        print(f"桥在跑  http://127.0.0.1:{res['port']}  pid={(res.get('state') or {}).get('pid')}")
        if "job" in res:
            j = res["job"]
            print(f"  /job    : id={j['id']}  files={j['files']}  imgDir={j['imgDir']}  submit={j['submit']}")
    else:
        if res["stopped"]:
            print(f"桥已停止，端口 {res['port']} 已释放（pid={res['pid']}）")
        else:
            print(f"!! 桥没停下来（pid={res['pid']}，端口仍在）" + (f"：{res.get('kill_error')}" if res.get("kill_error") else ""))
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
