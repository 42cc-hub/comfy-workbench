"""Submit a ComfyUI workflow (API format) and save the rendered image.

Why this exists next to `comfy_generate.mjs`: that script polls a fixed 150 x 2 s
= 300 s and then reports "not done in time". A 1664x2432 (4.05 MP) render on this
6 GB box takes ~326 s of sampling plus VAE decode, so the house script kills work
that is still running. This one takes --timeout.

Why the reads retry: while ComfyUI loads a checkpoint its event loop is blocked, so
the listening socket stops accepting and a poll gets `ConnectionRefusedError`. That
is transient and says nothing about the job — but it killed the poll loop and threw
away an image the server had already finished (seen twice on 2026-09-21). Reads now
retry; the submit POST stays single-shot so a retry can never double-submit.

usage:
    python comfy_run.py <workflow.json> <out.png> [--timeout 1800] [--poll 3]

exit codes: 0 ok / 2 node_errors / 3 execution error / 4 timeout / 5 no image
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE = "http://127.0.0.1:7187"
READ_RETRIES = 8


def _retry(fn, what):
    last = None
    for i in range(READ_RETRIES):
        try:
            return fn()
        except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
            last = e
            time.sleep(min(2.0 * (i + 1), 10.0))
    raise RuntimeError("%s failed after %d tries: %s" % (what, READ_RETRIES, last))


def get(base, path, timeout=30):
    def once():
        with urllib.request.urlopen(base + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    return _retry(once, "GET " + path)


def get_bytes(base, path, timeout=120):
    def once():
        with urllib.request.urlopen(base + path, timeout=timeout) as r:
            return r.read()
    return _retry(once, "GET " + path)


def post(base, path, payload, timeout=30):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(base + path, data=data,
                                headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("workflow")
    ap.add_argument("out")
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--timeout", type=float, default=1800.0)
    ap.add_argument("--poll", type=float, default=3.0)
    args = ap.parse_args()
    base = args.base.rstrip("/")

    with open(args.workflow, encoding="utf-8") as fh:
        prompt = json.load(fh)

    sub = post(base, "/prompt", {"prompt": prompt, "client_id": "dsh-comfy"})
    if sub.get("node_errors"):
        print("node_errors " + json.dumps(sub["node_errors"])[:600])
        return 2
    pid = sub.get("prompt_id")
    if not pid:
        print("no prompt_id " + json.dumps(sub)[:400])
        return 2
    print("submitted %s" % pid)

    t0 = time.time()
    while True:
        rec = get(base, "/history/" + pid).get(pid)
        if rec:
            status = (rec.get("status") or {}).get("status_str")
            if status == "error":
                print("gen error " + json.dumps(rec.get("status"))[:800])
                return 3
            outputs = rec.get("outputs") or {}
            if outputs:
                break
        if time.time() - t0 > args.timeout:
            print("timeout after %.0fs (job may still be running server-side)" % (time.time() - t0))
            return 4
        time.sleep(args.poll)

    img = None
    for out in (rec.get("outputs") or {}).values():
        if out.get("images"):
            img = out["images"][0]
            break
    if img is None:
        print("no image in outputs " + json.dumps(rec.get("outputs"))[:400])
        return 5

    q = "filename=%s&subfolder=%s&type=%s" % (
        urllib.parse.quote(img["filename"]),
        urllib.parse.quote(img.get("subfolder") or ""),
        urllib.parse.quote(img.get("type") or "output"))
    buf = get_bytes(base, "/view?" + q)
    with open(args.out, "wb") as fh:
        fh.write(buf)
    print("saved %s %d bytes from %s  (%.0fs)" % (args.out, len(buf), img["filename"],
                                                  time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
