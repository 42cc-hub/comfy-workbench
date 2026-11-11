# -*- coding: utf-8 -*-
"""体积阈值测试：造一个 gtest 组，塞 9MB(超限) / 4MB(警告) 的假 jpg。"""
import io
import json
import shutil
from pathlib import Path

TASK = Path(r"G:\task_manage\tasks\mtest_20261031")
src, dst = TASK / "publish" / "g1", TASK / "publish" / "gtest"
if dst.is_dir():
    shutil.rmtree(dst)
shutil.copytree(src, dst)

job = json.loads((dst / "job.json").read_text(encoding="utf-8"))
up = TASK / "uploads_img"
for name, mb in (("zz_9mb.jpg", 9), ("zz_4mb.jpg", 4)):
    p = up / name
    p.write_bytes(b"\xff\xd8\xff" + b"0" * (mb * 1024 * 1024))
    job["files"].append({"name": name, "filename": name, "asset": "TEST", "type": "image/jpeg"})
(dst / "job.json").write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
print("gtest 已建：", sorted(f["name"] for f in job["files"]))
