"""把十六进制命名的 LoRA 改成 {作品}_{人物英文名}_{人物中文名}，便于检索。

背景：有些下载器会把中文文件名编码成十六进制（例如 `E79FA5E69BB4E9B89FE699.YnQa.safetensors`
其实是「知更鸟…」），后果是**在 ComfyUI 里根本认不出来是谁**，也没法按角色搜索。

同时修正两处引用：
  - 元数据里的 `civitai.name`（有些工具按它显示名字）
  - 本仓库里引用旧文件名的 workflow json（改完顺手保持一致）

用法：
    python rename_hex_loras.py                 # 预览（不动文件）
    python rename_hex_loras.py --apply
"""
import argparse
import glob
import json
import os

LORAS = r"G:\ComfyUI_new\models\loras"
WORKFLOW_GLOB = r"G:\task_manage\roots\pixiv_publishing\task\**\wf\*.json"
LOG = r"G:\task_manage\roots\pixiv_publishing\task\theme20260924\wf\lora_rename_done.txt"

# 旧（十六进制）-> 新（{作品}_{英文名}_{中文名}；游戏名里的冒号在 Windows 上非法，去掉）
RENAMES = {
    "E79FA5E69BB4E9B89FE699.YnQa": "崩坏星穹铁道_Robin_知更鸟-晴歌",
    "E9B2B8E9B1BCE5A898Fix.wTK8": "DeepSeek_WhaleGirl_鲸鱼娘Fix",
}
COMPANIONS = (".safetensors", ".metadata.json", ".jpeg", ".preview.png", ".png")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真正执行；缺省只预览")
    a = ap.parse_args()
    log = []

    for p in glob.glob(os.path.join(LORAS, "**", "*.safetensors"), recursive=True):
        stem = os.path.basename(p)[: -len(".safetensors")]
        new = RENAMES.get(stem)
        if not new:
            continue
        d = os.path.dirname(p)
        for ext in COMPANIONS:
            src, dst = os.path.join(d, stem + ext), os.path.join(d, new + ext)
            if not os.path.exists(src):
                continue
            if os.path.exists(dst):
                log.append("SKIP 目标已存在 %s" % os.path.basename(dst))
                continue
            log.append("FILE %s -> %s" % (os.path.basename(src), os.path.basename(dst)))
            if a.apply:
                os.rename(src, dst)
        mp = os.path.join(d, new + ".metadata.json")
        if os.path.exists(mp):
            j = json.load(open(mp, encoding="utf-8"))
            c = j.get("civitai")
            if isinstance(c, dict) and c.get("name") != new:
                log.append("META civitai.name %s -> %s" % (c.get("name"), new))
                if a.apply:
                    c["name"] = new
                    json.dump(j, open(mp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    # 本仓库 workflow 里的旧引用
    n_ref = 0
    for f in glob.glob(WORKFLOW_GLOB, recursive=True):
        raw = open(f, encoding="utf-8").read()
        hit = False
        for old, new in RENAMES.items():
            if old in raw:
                raw = raw.replace(old, new)
                hit = True
        if hit:
            n_ref += 1
            log.append("REF  %s" % os.path.basename(f))
            if a.apply:
                open(f, "w", encoding="utf-8").write(raw)
    log.append("workflow 引用命中文件数: %d" % n_ref)

    open(LOG, "w", encoding="utf-8").write("\n".join(log))
    print("模式: %s    明细: %s" % ("APPLY" if a.apply else "PREVIEW", LOG))
    for line in log:
        print("  " + line)


if __name__ == "__main__":
    main()
