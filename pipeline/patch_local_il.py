r"""IL（Illustrious）版的局部重绘：和 wall_arrest\patch_local.py 同一套裁切/回贴逻辑，
只是采样栈换成 **Illustrious 底模 ＋ 角色 LoRA**（蓝砚那块脸要保住脸型，Anima 没有她的 LoRA）。

用法（和 patch_local.py 一致）：
    python patch_local_il.py BASE.png OUTDIR --mask M.png --canvas C.png --prompt p.json
           [--denoise 0.4] [--lora "..."] [--lora-strength 0.9]
           [--min-side 1024] [--min-sample 1280] [--max-side 1536] [--pad 120]
           [--dilate 4] [--feather 3] [--seed 7902] [--out-final F.png]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request

import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cjk_font import font  # noqa: E402

RUN = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'comfy_run.py')
PY = r'E:\conda\envs\sdenv\python.exe'
E = r'G:\ComfyUI_new\input\dsh_edit'


def options(node, key):
    oi = json.load(urllib.request.urlopen('http://127.0.0.1:7187/object_info/' + node, timeout=30))
    raw = oi[node]['input']['required'][key]
    if isinstance(raw, list):
        if raw and isinstance(raw[0], list):
            return list(raw[0])
        if len(raw) > 1 and isinstance(raw[1], dict) and 'options' in raw[1]:
            return list(raw[1]['options'])
        if all(isinstance(x, str) for x in raw):
            return list(raw)
    if isinstance(raw, dict):
        return list(raw.get('options', []))
    return []


def pick(lst, *wants):
    for w in wants:
        for n in lst:
            if w.lower() in n.lower():
                return n
    raise SystemExit('missing %s' % (wants,))


def build_mask(base, edited, threshold, dilate, feather):
    delta = np.abs(np.asarray(base, dtype=np.int16) - np.asarray(edited, dtype=np.int16)).max(axis=2)
    m = Image.fromarray(((delta > threshold).astype(np.uint8) * 255), mode='L')
    r = dilate
    while r > 0:
        step = min(r, 12)
        m = m.filter(ImageFilter.MaxFilter(step * 2 + 1))
        r -= step
    if feather:
        m = m.filter(ImageFilter.GaussianBlur(feather))
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('base')
    ap.add_argument('outdir')
    ap.add_argument('--edited', help='不给 --mask 时：人工改过的版本，用它和 base 的像素差当蒙版')
    ap.add_argument('--mask', help='直接给蒙版 PNG（human_canvas 涂的那张）')
    ap.add_argument('--canvas', help='--mask 模式下的画布，默认用 base')
    ap.add_argument('--lora', default='character\\character_c_lan yan (genshin impact)_nbe11_xl.safetensors')
    ap.add_argument('--lora-strength', type=float, default=0.9)
    ap.add_argument('--ckpt', default=None, help='默认自动挑 waiIllustrious')
    ap.add_argument('--prompt', required=True)
    ap.add_argument('--denoise', type=float, default=0.4)
    ap.add_argument('--steps', type=int, default=28)
    ap.add_argument('--cfg', type=float, default=6.5)
    ap.add_argument('--max-side', type=int, default=1536)
    ap.add_argument('--min-sample', type=int, default=1280)
    ap.add_argument('--min-side', type=int, default=1024)
    ap.add_argument('--pad', type=int, default=120)
    ap.add_argument('--dilate', type=int, default=4)
    ap.add_argument('--feather', type=int, default=3)
    ap.add_argument('--threshold', type=int, default=12)
    ap.add_argument('--seed', type=int, default=7902)
    ap.add_argument('--out-final')
    args = ap.parse_args()

    ckpt = args.ckpt or pick(options('CheckpointLoaderSimple', 'ckpt_name'), 'waiIllustrious')
    print('ckpt = %s\nlora = %s @ %.2f' % (ckpt, args.lora, args.lora_strength))

    os.makedirs(args.outdir, exist_ok=True)
    base = Image.open(args.base).convert('RGB')
    if args.mask:
        edited = Image.open(args.canvas).convert('RGB') if args.canvas else base
        if edited.size != base.size:
            raise SystemExit('canvas 尺寸 %s 与 base %s 不一致' % (edited.size, base.size))
        mask = Image.open(args.mask).convert('L')
        if mask.size != base.size:
            mask = mask.resize(base.size, Image.LANCZOS)
        print('用人工蒙版 %s（画布=%s）' % (args.mask, args.canvas or args.base))
    else:
        if not args.edited:
            raise SystemExit('要么给 --mask，要么给 --edited')
        edited = Image.open(args.edited).convert('RGB')
        if base.size != edited.size:
            raise SystemExit('size mismatch %s vs %s' % (base.size, edited.size))
        mask = build_mask(base, edited, args.threshold, args.dilate, args.feather)
    m = np.asarray(mask)
    ys, xs = np.where(m > 40)
    print('mask>40 %.3f%%  bbox x%d-%d y%d-%d' % (100.0 * (m > 40).mean(), xs.min(), xs.max(), ys.min(), ys.max()))
    mask.save(os.path.join(args.outdir, 'used_mask.png'))

    x0, x1 = max(0, xs.min() - args.pad), min(base.width, xs.max() + args.pad)
    y0, y1 = max(0, ys.min() - args.pad), min(base.height, ys.max() + args.pad)

    def grow(lo, hi, lim, target):
        if hi - lo < target:
            g = (target - (hi - lo)) // 2 + 1
            lo, hi = max(0, lo - g), min(lim, hi + g)
        return lo, hi

    x0, x1 = grow(x0, x1, base.width, args.min_side)
    y0, y1 = grow(y0, y1, base.height, args.min_side)
    x0 -= x0 % 8
    y0 -= y0 % 8
    x1 -= x1 % 8
    y1 -= y1 % 8
    box = (x0, y0, x1, y1)
    print('crop box %s size %s' % (box, (x1 - x0, y1 - y0)))

    crop_rgb = edited.crop(box)
    crop_mask = mask.crop(box)
    sw, sh = crop_rgb.size
    f = 1.0
    if args.max_side and max(sw, sh) > args.max_side:
        f = args.max_side / float(max(sw, sh))
    elif args.min_sample and max(sw, sh) < args.min_sample:
        f = args.min_sample / float(max(sw, sh))
    if abs(f - 1.0) > 1e-3:
        sw2, sh2 = max(8, int(sw * f) // 8 * 8), max(8, int(sh * f) // 8 * 8)
        sample_rgb = crop_rgb.resize((sw2, sh2), Image.LANCZOS)
        sample_mask = crop_mask.resize((sw2, sh2), Image.LANCZOS)
        print('裁剪块 %dx%d -> 采样 %dx%d' % (sw, sh, sw2, sh2))
    else:
        sample_rgb, sample_mask = crop_rgb, crop_mask
    rgba = sample_rgb.convert('RGBA')
    # LoadImage 的 MASK = 1 - alpha（nodes.py:1744-1745）⇒ alpha 里放反相蒙版
    rgba.putalpha(Image.fromarray(255 - np.asarray(sample_mask)))
    rgba.save(os.path.join(args.outdir, 'crop_rgba.png'))
    crop_rgb.save(os.path.join(args.outdir, 'crop_rgb.png'))
    os.makedirs(E, exist_ok=True)
    shutil.copyfile(os.path.join(args.outdir, 'crop_rgba.png'), os.path.join(E, 'patch_local_il.png'))

    pr = json.load(open(args.prompt, encoding='utf-8'))
    graph = {
        '1': {'class_type': 'CheckpointLoaderSimple', 'inputs': {'ckpt_name': ckpt}},
        '2': {'class_type': 'LoraLoader', 'inputs': {'model': ['1', 0], 'clip': ['1', 1], 'lora_name': args.lora,
                                                     'strength_model': args.lora_strength,
                                                     'strength_clip': args.lora_strength}},
        '3': {'class_type': 'CLIPTextEncode', 'inputs': {'text': pr['pos'], 'clip': ['2', 1]}},
        '4': {'class_type': 'CLIPTextEncode', 'inputs': {'text': pr['neg'], 'clip': ['2', 1]}},
        '5': {'class_type': 'LoadImage', 'inputs': {'image': 'dsh_edit/patch_local_il.png'}},
        '6': {'class_type': 'VAEEncode', 'inputs': {'pixels': ['5', 0], 'vae': ['1', 2]}},
        '7': {'class_type': 'SetLatentNoiseMask', 'inputs': {'samples': ['6', 0], 'mask': ['5', 1]}},
        '8': {'class_type': 'KSampler', 'inputs': {'seed': args.seed, 'steps': args.steps, 'cfg': args.cfg,
                                                   'sampler_name': 'dpmpp_2m', 'scheduler': 'karras',
                                                   'denoise': args.denoise, 'model': ['2', 0],
                                                   'positive': ['3', 0], 'negative': ['4', 0],
                                                   'latent_image': ['7', 0]}},
        '9': {'class_type': 'VAEDecode', 'inputs': {'samples': ['8', 0], 'vae': ['1', 2]}},
        '10': {'class_type': 'SaveImage', 'inputs': {'filename_prefix': 'dsh_patchlocal_il', 'images': ['9', 0]}},
    }
    wf = os.path.join(args.outdir, 'wf_patch_local_il.json')
    os.makedirs(os.path.dirname(wf), exist_ok=True)
    json.dump(graph, open(wf, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    repainted_path = os.path.join(args.outdir, 'patched_crop.png')
    r = subprocess.run([PY, RUN, wf, repainted_path, '--timeout', '1800'], capture_output=True, text=True)
    print('   repaint(%.2f): %s' % (args.denoise, (r.stdout.strip().splitlines() or ['(no output)'])[-1]), flush=True)
    if not os.path.exists(repainted_path):
        raise SystemExit('repaint failed: ' + r.stderr[-400:])

    new_crop = Image.open(repainted_path).convert('RGB')
    if new_crop.size != crop_rgb.size:
        new_crop = new_crop.resize(crop_rgb.size, Image.LANCZOS)
    mm = np.asarray(crop_mask).astype(np.float32)[..., None] / 255.0
    before = np.asarray(crop_rgb).astype(np.float32)
    after = np.asarray(new_crop).astype(np.float32)
    blended = np.clip(before * (1 - mm) + after * mm, 0, 255).astype(np.uint8)
    out = edited.copy()
    out.paste(Image.fromarray(blended), (box[0], box[1]))
    out_path = args.out_final or os.path.join(args.outdir, 'patched.png')
    out.save(out_path)
    print('patched -> %s %s' % (out_path, out.size))

    gap, lh = 8, 28
    tiles = [('before', Image.fromarray(before.astype(np.uint8))),
             ('after (%.2f)' % args.denoise, Image.fromarray(blended)),
             ('mask', Image.fromarray((mm[..., 0] * 255).astype(np.uint8)).convert('RGB'))]
    cw, ch = crop_rgb.size
    sheet = Image.new('RGB', (cw * 3 + gap * 2, ch + lh), (16, 16, 18))
    for i, (lab, t) in enumerate(tiles):
        sheet.paste(t, (i * (cw + gap), lh))
    d = ImageDraw.Draw(sheet)
    for i, (lab, _) in enumerate(tiles):
        d.text((i * (cw + gap) + 6, 4), lab, fill=(255, 220, 80), font=font(18))
    sheet.save(os.path.join(args.outdir, 'patch_sheet.png'))
    print('sheet -> %s' % os.path.join(args.outdir, 'patch_sheet.png'), flush=True)


if __name__ == '__main__':
    main()
