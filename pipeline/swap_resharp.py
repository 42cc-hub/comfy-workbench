"""把 15 张重做后的图换进各期：旧稿另存 *_2x.png 留档，再覆盖同名文件。

只覆盖文件名与尺寸都一致的（脚本会逐条校验尺寸，不一致就跳过并报告）。
用法：python swap_resharp.py
"""
import os
import shutil

from PIL import Image

W = r'G:\task_manage\roots\pixiv_publishing\task\wall_arrest20260925'
T = r'G:\task_manage\roots\pixiv_publishing\task\toilet_care20260927'
K = r'G:\task_manage\roots\pixiv_publishing\task\theme20260926'

# (现有交付稿, 新图, 说明)
SWAPS = [
    (W + r'\upload\final_01_2000.png', W + r'\resharp\final_01_2000.png', 'wall 01 逮捕红绳'),
    (W + r'\upload\final_02_2000.png', W + r'\resharp\final_02_2000.png', 'wall 02 armbinder'),
    (W + r'\upload\final_03_2000.png', W + r'\resharp\final_03_2000.png', 'wall 03 手铐'),
    (W + r'\upload\arrest2_01_front_2000.png', W + r'\resharp\arrest2_01_front_2000.png', 'wall 04 收监照正面'),
    (W + r'\upload\arrest2_02_profile_2000.png', W + r'\resharp\arrest2_02_profile_2000.png', 'wall 05 收监照侧面'),
    (W + r'\out_wall_final\jail_8102_patch04_2000x1524.png', W + r'\resharp\arrest3_02_jail_s8102_2000x1524.png', 'wall 06 狱中'),
    (T + r'\upload\toilet_01_2000x1568.png', T + r'\resharp\toilet_01_2000x1568.png', 'toilet 01 拎尿袋'),
    (T + r'\upload\toilet_02_2000x2624.png', T + r'\resharp\toilet_02_2000x2624.png', 'toilet 02 腿袋'),
    (T + r'\upload\toilet_03_2000x1334.png', T + r'\resharp\toilet_03_2000x1334.png', 'toilet 03 掐导管'),
    (T + r'\upload\toilet_04_2000x2624.png', T + r'\resharp\toilet_04_2000x2624.png', 'toilet 04 尿床'),
    (T + r'\upload\toilet_05_2000x2624.png', T + r'\resharp\toilet_05_2000x2624.png', 'toilet 05 公主抱'),
    (T + r'\upload\toilet_06_2000x2624.png', T + r'\resharp\toilet_06_2000x2624.png', 'toilet 06 马桶前'),
    (K + r'\upload\maid_front_2000.png', K + r'\resharp\maid_front_2000.png', '猫耳 01 maid front'),
    (K + r'\upload\maid_side_2000.png', K + r'\resharp\maid_side_2000.png', '猫耳 02 maid side'),
    (K + r'\upload\bunny_cat_2000.png', K + r'\resharp\bunny_cat_2000.png', '猫耳 03 bunny cat'),
]

# post/ 里各期的副本（值 = upload 里的源名，用于换完之后同步）
POST_COPIES = [
    (W + r'\post', {'01_arrest_rope_2000.png': W + r'\upload\final_01_2000.png',
                    '02_arrest_armbinder_2000.png': W + r'\upload\final_02_2000.png',
                    '03_arrest_cuffs_2000.png': W + r'\upload\final_03_2000.png',
                    '04_custody_front_2000.png': W + r'\upload\arrest2_01_front_2000.png',
                    '05_custody_profile_2000.png': W + r'\upload\arrest2_02_profile_2000.png',
                    '06_jail_2000x1524.png': W + r'\out_wall_final\jail_8102_patch04_2000x1524.png'}),
    (T + r'\post', {'01_wet_sheet_2000x2624.png': T + r'\upload\toilet_04_2000x2624.png',
                    '02_princess_carry_2000x2624.png': T + r'\upload\toilet_05_2000x2624.png',
                    '03_over_toilet_2000x2624.png': T + r'\upload\toilet_06_2000x2624.png',
                    '04_legbag_2000x2624.png': T + r'\upload\toilet_02_2000x2624.png',
                    '05_tube_2000x1334.png': T + r'\upload\toilet_03_2000x1334.png',
                    '06_care_bag_2000x1568.png': T + r'\upload\toilet_01_2000x1568.png'}),
]

if __name__ == '__main__':
    n_ok = 0
    for old, new, label in SWAPS:
        if not (os.path.exists(old) and os.path.exists(new)):
            print('%-24s 缺文件，跳过' % label)
            continue
        so, sn = Image.open(old).size, Image.open(new).size
        if so != sn:
            print('%-24s 尺寸不一致 %s vs %s，跳过' % (label, so, sn))
            continue
        arch = old.replace('.png', '_2x.png')
        if not os.path.exists(arch):                     # 留档只做一次
            shutil.copyfile(old, arch)
        shutil.copyfile(new, old)
        n_ok += 1
        print('%-24s OK  %s  (旧稿留档 %s)' % (label, so, os.path.basename(arch)))

    print('\n--- 同步 post/ 里的副本 ---')
    for pdir, mp in POST_COPIES:
        for dst_name, src in mp.items():
            dst = os.path.join(pdir, dst_name)
            if os.path.exists(src) and os.path.exists(dst):
                shutil.copyfile(src, dst)
                print('  %-34s <- %s  %s' % (dst_name, os.path.basename(src), Image.open(dst).size))
    print('\n换了 %d 张' % n_ok)
