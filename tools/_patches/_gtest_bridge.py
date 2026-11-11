# -*- coding: utf-8 -*-
"""验证桥能按 .jpg 文件名取图（peer 点名要确认的那条）。"""
import subprocess
import sys
import time
import urllib.request

JOB = r"G:\task_manage\tasks\mtest_20261031\publish\g1\job.json"
PORT = 8791
proc = subprocess.Popen([sys.executable, r"G:\task_manage\pipeline\pixiv_upload_bridge.py",
                         "--job", JOB, "--port", str(PORT)],
                        cwd=r"G:\task_manage", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(40):
        try:
            print("ping:", urllib.request.urlopen(f"http://127.0.0.1:{PORT}/ping", timeout=2).read().decode())
            break
        except Exception:
            time.sleep(0.25)
    name = "p01_cand_comfyui_temp_bqria.jpg"
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/file?name={name}", timeout=10) as r:
        body = r.read()
        print(f"file: status={r.status} type={r.headers.get('Content-Type')} bytes={len(body)}")
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/file?name=nope.jpg", timeout=5)
        print("missing name -> 200 ?!")
    except urllib.error.HTTPError as e:
        print("missing name ->", e.code)
    job = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/job", timeout=5).read().decode()
    print("job 首 90 字:", job[:90])
finally:
    proc.terminate()
    print("bridge stopped")
