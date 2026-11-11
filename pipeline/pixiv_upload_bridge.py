#!/usr/bin/env python3
"""本机任务服务：给油猴投稿代理脚本送任务与图片字节，并收回执。

**为什么需要它**：油猴脚本跑在网页里，网页 JS 无权按路径读取本地文件。
所以由本服务把 `job.json` 里点名的图片**按字节**发给脚本，脚本自己拼成真实的
`File` 对象交给 pixiv 的上传组件——这样人手就不用再拖文件了。

配套脚本：`pixiv_uploader.user.js`（用 `GET /userscript` 直接取，Tampermonkey 会
识别成安装页）。

**安全边界**：只监听 127.0.0.1，但服务在跑的时候，脚本生效的页面（pixiv 投稿页）
就能读到 `/job` 和它点名的文件。任务做完请停掉进程，别常驻。

用法：
    python pixiv_upload_bridge.py --job <job.json> [--port 8790]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PING = "dsh-pixiv-bridge"
HERE = os.path.dirname(os.path.abspath(__file__))
USERSCRIPT = os.path.join(HERE, "pixiv_uploader.user.js")


class Handler(BaseHTTPRequestHandler):
    job_path: str = ""
    job_dir: str = ""
    log_path: str = ""

    def log_message(self, fmt, *args):  # 静音默认 access log，噪音太大
        pass

    # ---------- helpers ----------

    def _cors(self) -> None:
        # pixiv 是 https 页面，请求 http://127.0.0.1 属于"公开页 → 本地网络"，
        # Chrome 的 Private Network Access 会要求这个头，否则拦截。
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Cache-Control", "no-store")

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _text(self, code: int, s: str) -> None:
        self._send(code, s.encode("utf-8"), "text/plain; charset=utf-8")

    def _load_job(self) -> dict:
        # 每次请求都重读：agent 可以在服务不重启的情况下改任务（比如把 submit 翻成 true）
        with open(self.job_path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def _safe_path(self, name: str) -> str | None:
        """`job.json` 里只写文件名；**同目录、`upload/`、`uploads_img/` 都找**，
        另外认 `job.json` 的 `imgDir`（相对本组目录）—— 这是 2026-10-06 加的，
        为了配合"图统一放 `uploads_img/`、投稿记录放 `uploads_job/g{n}/`"的结构。

        安全边界：`imgDir` 解析后**必须仍在任务根目录之内**（否则拒绝），避免 job.json
        被写歪之后桥把任意路径的文件送出去。"""
        base = os.path.basename(name or "")
        if not base:
            return None
        dirs = [self.job_dir,
                os.path.join(self.job_dir, "upload"),
                os.path.join(self.job_dir, "uploads_img")]
        try:
            img_dir = (self._load_job() or {}).get("imgDir")
        except Exception:
            img_dir = None
        if img_dir:
            task_root = self._task_root()
            d = os.path.abspath(os.path.join(self.job_dir, img_dir))
            if task_root and (d == task_root or d.startswith(task_root + os.sep)):
                dirs.insert(0, d)
        for cand in dirs:
            p = os.path.join(cand, base)
            if os.path.isfile(p):
                return p
        return None

    def _task_root(self) -> str | None:
        """任务根 = 从 job 目录往上第一个含 `status.json` 的目录（最多 4 级）。
        不能用"上两级"这种固定假设 —— `task/X/post2/` 只比任务根深一级。"""
        d = os.path.abspath(self.job_dir)
        for _ in range(5):
            if os.path.isfile(os.path.join(d, "status.json")):
                return d
            parent = os.path.dirname(d)
            if parent == d:
                break
            d = parent
        return None

    def _qs(self) -> dict:
        from urllib.parse import urlparse, parse_qs
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    # ---------- verbs ----------

    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):  # noqa: N802
        route = self.path.split("?")[0]
        try:
            if route == "/ping":
                return self._text(200, PING)
            if route == "/job":
                return self._json(200, self._load_job())
            if route in ("/userscript", "/pixiv_uploader.user.js"):
                # 带 .user.js 后缀的地址 Tampermonkey 才会识别成安装页
                with open(USERSCRIPT, "rb") as fh:
                    return self._send(200, fh.read(), "text/javascript; charset=utf-8")
            if route == "/file":
                path = self._safe_path(self._qs().get("name", ""))
                if not path:
                    return self._json(404, {"error": "no such file"})
                with open(path, "rb") as fh:
                    return self._send(200, fh.read(), "application/octet-stream")
            if route == "/text":
                path = self._safe_path(self._qs().get("name", ""))
                if not path:
                    return self._json(404, {"error": "no such text"})
                with open(path, "r", encoding="utf-8") as fh:
                    return self._text(200, fh.read())
            if route == "/report":
                if not os.path.isfile(self.log_path):
                    return self._json(200, [])
                out = []
                with open(self.log_path, "r", encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if line:
                            try:
                                out.append(json.loads(line))
                            except json.JSONDecodeError:
                                pass
                return self._json(200, out)
        except Exception as exc:  # 任何异常都回给脚本，方便在页面里看到原因
            return self._json(500, {"error": repr(exc)})
        return self._json(404, {"error": f"no route {route}"})

    def do_POST(self):  # noqa: N802
        route = self.path.split("?")[0]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if route != "/report":
            return self._json(404, {"error": f"no route {route}"})
        try:
            entry = json.loads(raw.decode("utf-8"))
        except Exception:
            entry = {"raw": raw.decode("utf-8", "replace")}
        # JSONL 追加：agent 直接读文件就行，不需要额外接口
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        print(f"[report] {json.dumps(entry, ensure_ascii=False)}", flush=True)
        return self._json(200, {"ok": True})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True, help="job.json 路径")
    ap.add_argument("--port", type=int, default=8790)
    args = ap.parse_args()

    Handler.job_path = os.path.abspath(args.job)
    Handler.job_dir = os.path.dirname(Handler.job_path)
    Handler.log_path = Handler.job_path + ".log"
    if not os.path.isfile(Handler.job_path):
        print(f"job file not found: {Handler.job_path}", file=sys.stderr)
        return 2

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"dsh pixiv bridge listening on http://127.0.0.1:{args.port}", flush=True)
    print(f"  job    : {Handler.job_path}", flush=True)
    print(f"  dir    : {Handler.job_dir}", flush=True)
    print(f"  log    : {Handler.log_path}", flush=True)
    print(f"  脚本安装: http://127.0.0.1:{args.port}/userscript", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
