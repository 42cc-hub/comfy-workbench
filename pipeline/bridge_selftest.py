"""桥 `imgDir` 补丁的验证：只走本机 HTTP，**不接触 pixiv、不投稿**。

测试放在真实的期目录里（`task/tail_utility/_imgdir_test/`），这样能同时验证
"任务根＝含 status.json 的那一级"这条安全边界。

用法：python _bridge_imgdir_test.py
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
PORT = 8793
from paths import TASKS_ROOT  # noqa: E402  迁移后
TASK = os.path.join(TASKS_ROOT, "tail_utility")
TEST = os.path.join(TASK, "_imgdir_test")
# ⚠ 2026-10-11 修：夹具原来指向旧布局 `post2/upload`（已不存在）⇒ 自检在 GET /file 处 404。
#   现行标准是「图放任务级 `uploads_img/`，job.json 用 `imgDir` 指过去」（与 g2 的 `../../uploads_img` 同一目标）。
IMG_NAME = "01_bed_tailwrap_2000.png"
IMG_SRC = os.path.join(TASK, "uploads_img", IMG_NAME)
IMG_DIR = "../uploads_img"          # 相对 _imgdir_test/ 解析 ⇒ 任务根的 uploads_img/
OUTSIDE = os.path.join(HERE, "pixiv_upload_bridge.py")   # 任务根之外的文件，用来试越界


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def write_job(jp, img_dir):
    job = {"id": "bridge-imgdir-test", "title": "imgDir 验证（不投稿）",
           "files": [{"name": IMG_NAME, "filename": IMG_NAME}],
           "imgDir": img_dir, "submit": False}
    io.open(jp, "w", encoding="utf-8").write(json.dumps(job, ensure_ascii=False, indent=2))


def main():
    if not os.path.isfile(IMG_SRC):
        print("!! 夹具图不存在：%s（自检需要一张真实的期内成稿图）" % IMG_SRC)
        return 1
    shutil.rmtree(TEST, ignore_errors=True)
    os.makedirs(TEST)
    jp = os.path.join(TEST, "job.json")
    write_job(jp, IMG_DIR)                    # 相对 _imgdir_test/ 解析
    proc = subprocess.Popen([PY, "-X", "utf8", os.path.join(HERE, "pixiv_upload_bridge.py"),
                             "--job", jp, "--port", str(PORT)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace")
    ok = False
    try:
        base = "http://127.0.0.1:%d" % PORT
        for _ in range(40):
            try:
                if urllib.request.urlopen(base + "/ping", timeout=2).read().decode() == "dsh-pixiv-bridge":
                    break
            except Exception:
                time.sleep(0.4)
        else:
            print("!! 桥没起来"); return 1

        print("job_dir =", TEST)
        print("GET /job →", json.loads(urllib.request.urlopen(base + "/job", timeout=10)
                                       .read().decode("utf-8")).get("imgDir"))
        data = urllib.request.urlopen(base + "/file?name=" + IMG_NAME, timeout=30).read()
        tmp = os.path.join(TEST, "_got.png")
        io.open(tmp, "wb").write(data)
        a, b = sha(IMG_SRC), sha(tmp)
        print("真图   :", a)
        print("桥发来 :", b, "(%d 字节)" % len(data))
        ok = (a == b)
        print("== imgDir 生效：", "✓ 一致" if ok else "✗ 不一致")

        # 越界保护：把 imgDir 指到任务根之外，必须被拒
        write_job(jp, "../../pipeline")
        try:
            urllib.request.urlopen(base + "/file?name=" + os.path.basename(OUTSIDE), timeout=10).read()
            print("== 越界保护：✗ 竟然取到了（应拒绝）")
        except Exception as e:
            print("== 越界保护：✓ 已拒绝（HTTP %s）" % getattr(e, "code", e))
        return 0 if ok else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(TEST, ignore_errors=True)
        print("（测试目录已删除）")


if __name__ == "__main__":
    sys.exit(main())
