"""把受"2x-AnimeJaNai（偏软）"影响的待投稿图，用 4x-AnimeSharp 重做一遍。

规则：
- 优先用**原生尺寸的源**（重绘/手改的最终稿），4x 后 Lanczos 降到交付宽；
- 若 4x 后像素数过大（> MAX_MP），先把源缩到能承受的尺寸再 4x（"缩小后放大"，用户 2026-09-25 建议的路子）；
- 产物写到各项目的 `resharp/`，**不覆盖现有交付稿**，等用户确认再换。
"""
import json
import os
import shutil
import subprocess

from PIL import Image

RUN = r'G:\ComfyUI_new\agent_work\pixiv_publishing\pipeline\comfy_run.py'
PY = r'E:\conda\envs\sdenv\python.exe'
E = r'G:\ComfyUI_new\input\dsh_edit'
UP = '4x-AnimeSharp.pth'
MAX_MP = 52.0          # 4x 中间结果的像素上限（6GB 卡实测 ~50MP 可行）
TARGET_W = 2000

W = r'G:\task_manage\roots\pixiv_publishing\task\wall_arrest20260925'
T = r'G:\task_manage\roots\pixiv_publishing\task\toilet_care20260927'
K = r'G:\task_manage\roots\pixiv_publishing\task\theme20260926'
WH = r'G:\task_manage\roots\pixiv_publishing\task\whale_ring_suspension_1006'   # 2026-10-11 追加

# (源文件, 输出目录, 输出名, 交付宽)
JOBS = [
    # wall_arrest：逮捕三张用用户自己的原生渲染；收监照/狱中用 2000 宽交付稿（原生链已被 2x 污染）
    (W + r'\upload\final_01.png', W + r'\resharp', 'final_01_2000.png', 2000),
    (W + r'\upload\final_02.png', W + r'\resharp', 'final_02_2000.png', 2000),
    (W + r'\upload\final_03.png', W + r'\resharp', 'final_03_2000.png', 2000),
    (W + r'\upload\arrest2_01_front_2000.png', W + r'\resharp', 'arrest2_01_front_2000.png', 2000),
    (W + r'\upload\arrest2_02_profile_2000.png', W + r'\resharp', 'arrest2_02_profile_2000.png', 2000),
    (W + r'\out_wall_final\jail_8102_patch04_2000x1524.png', W + r'\resharp', 'arrest3_02_jail_s8102_2000x1524.png', 2000),
    # toilet_care：02/03/04/05/06 有原生源；01 只有 2000 宽那一版
    (T + r'\out_shot1\shot1_hands06b_2000.png', T + r'\resharp', 'toilet_01_2000x1568.png', 2000),
    (T + r'\out_shot2\shot2_9201_patch04.png', T + r'\resharp', 'toilet_02_2000x2624.png', 2000),
    (T + r'\out_shot3\shot3_9301_scene025.png', T + r'\resharp', 'toilet_03_2000x1334.png', 2000),
    (T + r'\out_shot4\shot4_9421_wet04b.png', T + r'\resharp', 'toilet_04_2000x2624.png', 2000),
    (T + r'\out_shot5\shot5_s9521.png', T + r'\resharp', 'toilet_05_2000x2624.png', 2000),
    (T + r'\out_shot6\shot6_hand05.png', T + r'\resharp', 'toilet_06_2000x2624.png', 2000),
    # theme20260926 猫耳：源是 candidates 下三张
    (K + r'\candidates\neck1.png', K + r'\resharp', 'maid_front_2000.png', 2000),
    (K + r'\candidates\sf1.png', K + r'\resharp', 'maid_side_2000.png', 2000),
    (K + r'\candidates\smart4_final.png', K + r'\resharp', 'bunny_cat_2000.png', 2000),
    # whale_ring_suspension_1006（2026-10-11）：s1 的两张定稿是用户原生 1088 宽，
    # 要跟同组的 2000 宽那两张一起投 ⇒ 按用户要求对齐到交付宽 2000。
    (WH + r'\art\s1\s1-01\final.png', WH + r'\.runtime\upscale', '01_ring_a_2000.png', 2000),
    (WH + r'\art\s1\s1-02\final.png', WH + r'\.runtime\upscale', '02_ring_b_2000.png', 2000),
]


def prep(src, tag):
    """按显存上限决定是否先缩小；返回送进 4x 的图片路径。"""
    im = Image.open(src)
    w, h = im.size
    mp4 = (w * 4) * (h * 4) / 1e6
    work = im
    if mp4 > MAX_MP:
        f = (MAX_MP / mp4) ** 0.5
        nw, nh = max(64, int(w * f)), max(64, int(h * f))
        work = im.resize((nw, nh), Image.LANCZOS)
        print('   [%s] 4x 会到 %.0fMP，先把源 %dx%d 缩到 %dx%d' % (tag, mp4, w, h, nw, nh), flush=True)
    os.makedirs(E, exist_ok=True)
    p = os.path.join(E, 'resharp_%s.png' % tag)
    work.convert('RGB').save(p)
    return p


def run_one(src, outdir, outname, target_w):
    tag = os.path.splitext(outname)[0]
    if not os.path.exists(src):
        print('!! 源缺失，跳过：%s' % src, flush=True)
        return None
    os.makedirs(outdir, exist_ok=True)
    stage = prep(src, tag)
    w, h = Image.open(src).size
    th = int(round(h * target_w / float(w) / 2) * 2)
    g = {
        '1': {'class_type': 'LoadImage', 'inputs': {'image': 'dsh_edit/%s' % os.path.basename(stage)}},
        '2': {'class_type': 'UpscaleModelLoader', 'inputs': {'model_name': UP}},
        '3': {'class_type': 'ImageUpscaleWithModel', 'inputs': {'upscale_model': ['2', 0], 'image': ['1', 0]}},
        '4': {'class_type': 'ImageScale', 'inputs': {'image': ['3', 0], 'upscale_method': 'lanczos',
                                                     'width': target_w, 'height': th, 'crop': 'disabled'}},
        '5': {'class_type': 'SaveImage', 'inputs': {'filename_prefix': 'dsh_resharp_%s' % tag, 'images': ['4', 0]}},
    }
    wf = os.path.join(outdir, 'wf_%s.json' % tag)
    json.dump(g, open(wf, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    out = os.path.join(outdir, outname)
    r = subprocess.run([PY, RUN, wf, out, '--timeout', '3600'], capture_output=True, text=True)
    ok = os.path.exists(out)
    print('   [%s] %s -> %s' % (tag, 'OK' if ok else 'FAIL', Image.open(out).size if ok else r.stderr[-200:]),
          flush=True)
    return out if ok else None


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='批量交付放大（4x-AnimeSharp → Lanczos 到交付宽）')
    ap.add_argument('--only', default=None, help='只跑 outname 里含这个子串的任务（如 --only _ring_）')
    ap.add_argument('--dry-run', action='store_true', help='只列出会跑哪些')
    a = ap.parse_args()
    jobs = [j for j in JOBS if (a.only is None or a.only in j[2])]
    if a.only is not None:
        print('筛选 --only %r ⇒ %d/%d 条' % (a.only, len(jobs), len(JOBS)), flush=True)
    if a.dry_run:
        for src, outdir, outname, tw in jobs:
            print('  %-28s ← %s' % (outname, src), flush=True)
        raise SystemExit(0)
    done = []
    for src, outdir, outname, tw in jobs:
        print('=== %s' % outname, flush=True)
        o = run_one(src, outdir, outname, tw)
        if o:
            done.append(o)
    print('\n完成 %d/%d' % (len(done), len(jobs)), flush=True)
    for d in done:
        print('  ', d, flush=True)
