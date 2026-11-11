"""逐对比锐度：旧（2x-AnimeJaNai 血统）vs 新（4x-AnimeSharp 重做）。打印提升百分比。

用法：python compare_sharp_pairs.py
"""
import os

import numpy as np
from PIL import Image
from numpy.lib.stride_tricks import sliding_window_view

W = r'G:\task_manage\roots\pixiv_publishing\task\wall_arrest20260925'
T = r'G:\task_manage\roots\pixiv_publishing\task\toilet_care20260927'
K = r'G:\task_manage\roots\pixiv_publishing\task\theme20260926'

PAIRS = [
    (W + r'\upload\final_01_2000.png', W + r'\resharp\final_01_2000.png', 'wall_arrest 01 逮捕红绳'),
    (W + r'\upload\final_02_2000.png', W + r'\resharp\final_02_2000.png', 'wall_arrest 02 armbinder'),
    (W + r'\upload\final_03_2000.png', W + r'\resharp\final_03_2000.png', 'wall_arrest 03 手铐'),
    (W + r'\upload\arrest2_01_front_2000.png', W + r'\resharp\arrest2_01_front_2000.png', 'wall_arrest 04 收监照正面'),
    (W + r'\upload\arrest2_02_profile_2000.png', W + r'\resharp\arrest2_02_profile_2000.png', 'wall_arrest 05 收监照侧面'),
    (W + r'\out_wall_final\jail_8102_patch04_2000x1524.png', W + r'\resharp\arrest3_02_jail_s8102_2000x1524.png', 'wall_arrest 06 狱中'),
    (T + r'\upload\toilet_01_2000x1568.png', T + r'\resharp\toilet_01_2000x1568.png', 'toilet 01 拎尿袋'),
    (T + r'\upload\toilet_02_2000x2624.png', T + r'\resharp\toilet_02_2000x2624.png', 'toilet 02 腿袋'),
    (T + r'\upload\toilet_03_2000x1334.png', T + r'\resharp\toilet_03_2000x1334.png', 'toilet 03 掐导管'),
    (T + r'\upload\toilet_04_2000x2624.png', T + r'\resharp\toilet_04_2000x2624.png', 'toilet 04 尿床'),
    (T + r'\upload\toilet_05_2000x2624.png', T + r'\resharp\toilet_05_2000x2624.png', 'toilet 05 公主抱'),
    (T + r'\upload\toilet_06_2000x2624.png', T + r'\resharp\toilet_06_2000x2624.png', 'toilet 06 马桶前'),
    (K + r'\upload\maid_front_2000.png', K + r'\resharp\maid_front_2000.png', 'nekomimi 01 maid front'),
    (K + r'\upload\maid_side_2000.png', K + r'\resharp\maid_side_2000.png', 'nekomimi 02 maid side'),
    (K + r'\upload\bunny_cat_2000.png', K + r'\resharp\bunny_cat_2000.png', 'nekomimi 03 bunny cat'),
]


def lap(p):
    a = np.asarray(Image.open(p).convert('L')).astype(np.float32)
    k = np.array([[0, 1, 0], [1, -4, 1], [0, 1, 0]], dtype=np.float32)
    w = sliding_window_view(a, (3, 3))
    lapv = np.abs((w * k).sum(axis=(2, 3)))
    return float(lapv.mean()), float(np.percentile(lapv, 99))


print('%-26s %8s %8s -> %8s %8s   %s' % ('图', '旧均值', '旧P99', '新均值', '新P99', '提升'))
rows = []
for old, new, name in PAIRS:
    if not (os.path.exists(old) and os.path.exists(new)):
        print('%-26s （缺文件，跳过）' % name)
        continue
    o1, o2 = lap(old)
    n1, n2 = lap(new)
    up = (n1 / o1 - 1) * 100
    rows.append(up)
    print('%-26s %8.2f %8.1f -> %8.2f %8.1f   %+5.1f%%' % (name, o1, o2, n1, n2, up))
if rows:
    print('\n平均提升 %+.1f%%（中位 %+.1f%%），共 %d 张' %
          (sum(rows) / len(rows), float(np.median(rows)), len(rows)))
