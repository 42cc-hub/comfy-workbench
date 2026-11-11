#!/usr/bin/env python3
"""把绳子骨架拆成"节点 + 边"，并判定：**干净条状段 / 交叉(X) / 打结(K) / 毛刺**。

为什么必须拆：绳子交叉投影到平面上，骨架里一定出现 3 度（T）或 4 度（X）节点 —— 这不是提取失败。
真正要分开的是两类东西：
  · **连续条状区**（edge）：两端节点之间的 deg=2 链，宽度均匀、曲率平滑 ⇒ 纹理可以按"沿一条带子"生成，
    质量有保证；
  · **交叉/打结区**（node 邻域）：这里没有单一的"带子"，要么是上下叠压（要决定谁压谁 + 接触阴影），
    要么是打结（多股缠绕、局部鼓包）⇒ 必须特殊处理，不能当普通条状区画。

判据（都可量化、可调）：
  bulge   = 节点邻域内 DT 最大值 / 该处各条边的平均半径。
            两根等粗绳子**垂直交叉**时，并集的局部最大内切半径 = √2·r ≈ 1.41r（实测 1.44），
            所以 bulg 明显超过 ~1.6 就不是"两根穿过"，而是**多股重叠/打结**。
  pairing = 节点上的边两两配对（方向最"对冲"的配一起），分数 = 两条边在节点处是否近似共线。
            全部边都能配上且分数高 ⇒ **交叉**；配不上 / 分数低 ⇒ **打结**（三岔、拐折）。
  spur    = 很短且远端是端点的边 ⇒ 人涂笔触的毛刺，删掉（否则交叉口会被毛刺带偏）。
  另外还做三步图化简，否则细化骨架的 2×2 像素簇与 1–2 px 小边会把一条干净曲线判成几十个交叉：
            ① 短边收缩（并节点）② 二度节点按共线拼接 ③ 去掉过短残段。

用法：
    python rope_segments.py SRC --out-dir D [--source alpha] [--bulge 1.6] [--pair-cos 0.5]
    python rope_segments.py --selftest        # 合成三例（干净曲线/十字交叉/三股重叠）验判据
输出：
    segments.json      节点/边/交叉配对/打结，全部可复核
    strip_mask.png     干净条状区（= 可以放心生成纹理的地方）
    junction_mask.png  交叉=1、打结=2
    knot_mask.png      打结 + 局部鼓包（要特殊处理的区域）
    overlay.png        上色骨架：绿=条状段 黄=交叉 红=打结 品红=毛刺
    strip_paths.json   条状段的走向（交给 rope_texture.py render --path 直接用）
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rope_texture import mask_from_source, clean_mask, prune_skeleton, skeletonize_mask  # noqa: E402

NB = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


def neighbours(p, h, w):
    y, x = p
    for dy, dx in NB:
        ny, nx = y + dy, x + dx
        if 0 <= ny < h and 0 <= nx < w:
            yield (ny, nx)


# ---------------------------------------------------------------- 1. 建图（像素级）


# ---------------------------------------------------------------- 1b. （已废弃）遍历骨架建图
# ⚠ 下面这一组（build_graph / orient_edges / contract_short_edges / simplify_degree2 / finalize /
#   classify）是 2026-09-26 的第一版做法，**已废弃**：细化骨架里的 2×2 像素簇与短毛刺会让
#   "按度=2 建图"把一条干净曲线切成几十段短链（实测 891 px 骨架只走到 362 px），
#   再靠方向校验 + 拼接去救，越救越脆。正式路径改用 components_and_nodes（连通块法）。
#   保留它们只为对照与 rope_test/debug_stages.py 的分步诊断。


def build_graph(skel: np.ndarray):
    """骨架 → 节点（dict）与边（chain 按 a→b 顺序）。边用节点**对象**引用，方便后面收缩/拼接。"""
    h, w = skel.shape
    pix = set(zip(*np.nonzero(skel)))
    deg = {p: sum(1 for n in neighbours(p, h, w) if n in pix) for p in pix}
    node_px = {p for p, d in deg.items() if d != 2}

    node_of, nodes = {}, []
    for p in sorted(node_px):
        if p in node_of:
            continue
        comp, stack = [], [p]
        node_of[p] = len(nodes)
        while stack:
            q = stack.pop()
            comp.append(q)
            for n in neighbours(q, h, w):
                if n in node_px and n not in node_of:
                    node_of[n] = len(nodes)
                    stack.append(n)
        ys = [q[0] for q in comp]
        xs = [q[1] for q in comp]
        nodes.append({'px': comp, 'center': (sum(ys) / len(ys), sum(xs) / len(xs)),
                      'kind': 'junction' if len(comp) > 1 or deg[comp[0]] >= 3 else 'endpoint'})

    edges, seen, visited = [], set(), set()
    for node in nodes:
        for start in node['px']:
            for nb in neighbours(start, h, w):
                if nb not in pix or nb in node_of or (start, nb) in seen:
                    continue
                chain, prev, cur = [], start, nb
                seen.add((start, nb))
                visited.add(start)
                end_node = None
                while True:
                    chain.append(cur)
                    visited.add(cur)
                    nxt = [n for n in neighbours(cur, h, w) if n in pix and n not in visited]
                    hit = [n for n in nxt if n in node_of]
                    if hit:
                        seen.add((cur, hit[0]))
                        end_node = nodes[node_of[hit[0]]]
                        break
                    nxt = [n for n in nxt if n not in node_of]
                    if not nxt:
                        # 死胡同：骨架的 2×2 像素簇会让 8 邻域贪心走法卡住。**先在 ≤3 px 内
                        # 跳到最近的未访问像素续走**，跳 ≤3 是安全的（split_jumps 阈值 4）；
                        # 否则链条会中途断掉，剩下那截既不挨着节点、也不在链里 → 永久丢失
                        # （实测：891 px 骨架只走到了 362 px）。
                        left = [p for p in pix if p not in visited]
                        if left:
                            cand = min(left, key=lambda p: (p[0] - cur[0]) ** 2 + (p[1] - cur[1]) ** 2)
                            if (cand[0] - cur[0]) ** 2 + (cand[1] - cur[1]) ** 2 <= 9:
                                prev, cur = cur, cand
                                continue
                        break
                    prev, cur = cur, nxt[0]
                edges.append({'a': node, 'b': end_node, 'chain': chain})

    uniq = {}
    for e in edges:
        key = frozenset(e['chain'])
        if not key:
            continue
        if key not in uniq:
            uniq[key] = e
        elif uniq[key]['b'] is None and e['b'] is not None:
            uniq[key] = e
    return nodes, list(uniq.values())


def orient_edges(nodes, edges):
    """保证每条边的 chain 是 **a → b** 顺序。

    为什么要单独校一遍：同一条边可能被从两头各走一次，去重时保留的那条**方向未必对**；
    方向反了会在后面的"二度节点拼接"里产生几十像素的跳变（实测 28–83 px），
    渲染出来就是绳子中段凭空消失（周期性白洞）。
    """
    nbrs = {}
    for e in edges:
        if e['b'] is None:
            continue
        a_px = {p for p in e['a']['px']}
        b_px = {p for p in e['b']['px']}
        head, tail = e['chain'][0], e['chain'][-1]
        fwd = (any(n in a_px for n in neighbours(head, 1 << 30, 1 << 30)) if False else
               any((head[0] + dy, head[1] + dx) in a_px for dy, dx in NB)) and \
              (any((tail[0] + dy, tail[1] + dx) in b_px for dy, dx in NB))
        if not fwd:
            rev = (any((head[0] + dy, head[1] + dx) in b_px for dy, dx in NB)) and \
                  (any((tail[0] + dy, tail[1] + dx) in a_px for dy, dx in NB))
            if rev:
                e['chain'] = e['chain'][::-1]
            else:
                e['a'], e['b'] = e['b'], e['a']
                e['chain'] = e['chain'][::-1]
    return edges


def edge_stats(chain, dist):
    ch = np.asarray(chain, dtype=np.float64)
    length = float(np.linalg.norm(np.diff(ch, axis=0), axis=1).sum()) if len(chain) > 1 else 0.0
    r = np.array([dist[y, x] for (y, x) in chain], dtype=np.float64) if chain else np.zeros(1)
    return {'length': length, 'r_mean': float(r.mean()), 'r_max': float(r.max()),
            'r_min': float(r.min()), 'r_cv': float(r.std() / max(r.mean(), 1e-6))}


def end_dir(chain, center, k=14):
    """从节点往外看第 k 个点的方向（单位向量）。"""
    if len(chain) < 2:
        return None
    pick = chain[min(k, len(chain) - 1)]
    v = np.array([pick[0] - center[0], pick[1] - center[1]], dtype=np.float64)
    n = np.linalg.norm(v)
    return v / n if n > 1e-6 else None


# ---------------------------------------------------------------- 2. 图化简


def contract_short_edges(nodes, edges, min_len):
    parent = {id(n): id(n) for n in nodes}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for e in edges:
        if e['b'] is not None and e['stats']['length'] < min_len:
            ra, rb = find(id(e['a'])), find(id(e['b']))
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)

    groups, new_nodes = {}, []
    for n in nodes:
        groups.setdefault(find(id(n)), []).append(n)
    node_map = {}
    for root, members in sorted(groups.items()):
        if len(members) == 1:
            merged = members[0]
        else:
            px = [p for m in members for p in m['px']]
            ys = [p[0] for p in px]
            xs = [p[1] for p in px]
            merged = {'px': px, 'center': (sum(ys) / len(ys), sum(xs) / len(xs)),
                      'kind': 'junction', 'merged': len(members)}
        for m in members:
            node_map[id(m)] = merged
        new_nodes.append(merged)

    out = []
    for e in edges:
        a, b = node_map[id(e['a'])], node_map[id(e['b'])] if e['b'] is not None else None
        if b is not None and a is b:
            continue
        out.append({'a': a, 'b': b, 'chain': e['chain']})
    return new_nodes, out


def simplify_degree2(nodes, edges, pair_cos=0.5):
    """二度节点若两条边近似共线 ⇒ 拼成一条边（只是骨架台阶，不是真分叉）。"""
    while True:
        inc = {}
        for k, e in enumerate(edges):
            inc.setdefault(id(e['a']), []).append(k)
            if e['b'] is not None:
                inc.setdefault(id(e['b']), []).append(k)
        done = True
        for n in list(nodes):
            ks = inc.get(id(n), [])
            if n['kind'] == 'endpoint' or len(ks) != 2:
                continue
            k1, k2 = ks
            e1, e2 = edges[k1], edges[k2]

            def out_chain(e):
                return e['chain'] if e['a'] is n else e['chain'][::-1]

            def other(e):
                return e['b'] if e['a'] is n else e['a']

            o1, o2 = other(e1), other(e2)
            if o1 is None or o2 is None:
                continue
            c1, c2 = out_chain(e1), out_chain(e2)
            d1 = end_dir(c1, n['center'])
            d2 = end_dir(c2, n['center'])
            if d1 is None or d2 is None:
                continue
            if o1 is o2:
                continue                               # 别拼成自环
            # 二度节点就是"拐弯"，**无条件拼接**：绳子本来就会拐弯，拐点必须留在条状段里
            # （以前按"共线"过滤，结果真实手涂件在拐弯处被误判成 1 个打结节点）。
            edges = [e for j, e in enumerate(edges) if j not in (k1, k2)]
            edges.append({'a': o1, 'b': o2, 'chain': list(reversed(c1)) + list(c2)})
            nodes.remove(n)
            done = False
            break
        if done:
            return nodes, edges


def _walk_from(start, pix):
    """从 start 起贪心走，带 ≤3 px 跳格续走；走过的点从 pix 里删掉，返回有序点。"""
    order = [start]
    pix.discard(start)
    cur = start
    while pix:
        nxt = [n for n in ((cur[0] + dy, cur[1] + dx) for dy, dx in NB) if n in pix]
        if nxt:
            nxt.sort(key=lambda n: sum(1 for m in ((n[0] + dy, n[1] + dx) for dy, dx in NB) if m in pix))
            cur = nxt[0]
        else:
            cand = min(pix, key=lambda p: (p[0] - cur[0]) ** 2 + (p[1] - cur[1]) ** 2)
            if (cand[0] - cur[0]) ** 2 + (cand[1] - cur[1]) ** 2 > 9:
                break
            cur = cand
        order.append(cur)
        pix.discard(cur)
    return order


def reorder_chain(pixels, a_px):
    """从像素集合**重新走出**一条连续链。

    为什么不信任前面的 chain 顺序：边会被去重/收缩/拼接反复改写，顺序错一次就在链里留下
    几十像素的跳变，渲染时表现为绳子中段消失（白洞）。重新走是构造性保证（步长 1–1.4 px）。

    **两端都要走**：起点常落在弧的中间，只朝一头走会丢掉另一半
    （实测 722 px 骨架只走出 181 px）。
    """
    pix = set(pixels)
    if not pix:
        return []
    start = None
    for p in sorted(pix):
        if any((p[0] + dy, p[1] + dx) in a_px for dy, dx in NB):
            start = p
            break
    if start is None:
        deg = {p: sum(1 for n in ((p[0] + dy, p[1] + dx) for dy, dx in NB) if n in pix) for p in pix}
        start = min(pix, key=lambda p: (deg[p], p))       # 取端点（度最小）当起点更稳
    order = _walk_from(start, pix)
    while pix:
        joined = False
        for end, prepend in ((order[0], True), (order[-1], False)):
            cand = min(pix, key=lambda p: (p[0] - end[0]) ** 2 + (p[1] - end[1]) ** 2)
            if (cand[0] - end[0]) ** 2 + (cand[1] - end[1]) ** 2 <= 9:
                seg = _walk_from(cand, pix)
                order = (seg[::-1] + order) if prepend else (order + seg)
                joined = True
                break
        if not joined:
            break
    return order


def finalize(nodes, edges):
    """对象引用 → 下标；补 stats；清理孤立节点；**重排每条边的链**保证连续。"""
    used = set()
    for e in edges:
        used.add(id(e['a']))
        if e['b'] is not None:
            used.add(id(e['b']))
    nodes = [n for n in nodes if id(n) in used]
    idx = {id(n): j for j, n in enumerate(nodes)}
    for j, n in enumerate(nodes):
        n['i'] = j
    out = []
    for e in edges:
        if e['b'] is None:
            continue                                   # 断头（蒙版里有洞）先丢
        chain = reorder_chain(e['chain'], {p for p in e['a']['px']})
        if len(chain) < 2:
            continue
        out.append({'a': idx[id(e['a'])], 'b': idx[id(e['b'])], 'chain': chain})
    return nodes, out


def components_and_nodes(skel, dist, r_med, node_grow=2.2, min_len=10):
    """**构造式**拆分：先找节点簇（8 邻域数 != 2 的像素），挖掉它们周围 2.2r 的圆，
    剩下的连通块就是"连续条状段" —— 每条必然是简单弧，连续性有构造保证。

    为什么不用"遍历骨架建图"：细化后的骨架到处是 2×2 像素簇和短毛刺，
    按度=2 建图会把一条干净曲线切成几十段短链（实测 891 px 只走到 362 px），
    再靠拼接修复是越修越脆。连通块法没有这个自由度。
    """
    h, w = skel.shape
    nb = cv2.filter2D(skel.astype(np.uint8), -1, np.ones((3, 3), np.uint8),
                      borderType=cv2.BORDER_CONSTANT) - skel.astype(np.uint8)
    node_px = (skel & ((nb >= 3) | (nb == 0))).astype(np.uint8)
    node_px = cv2.dilate(node_px, np.ones((3, 3), np.uint8))          # 相邻节点像素并簇
    n_lab, n_map = cv2.connectedComponents(node_px, 8)

    R = max(2.2 * r_med, 5.0)
    keep = np.ones_like(skel, np.uint8)
    nodes = []
    for i in range(1, n_lab):
        ys, xs = np.nonzero(n_map == i)
        cy, cx = float(ys.mean()), float(xs.mean())
        local_r = float(dist[max(0, int(cy) - 6):int(cy) + 7,
                             max(0, int(cx) - 6):int(cx) + 7].max())
        rad = max(R, node_grow * max(local_r, 1.0))
        cv2.circle(keep, (int(round(cx)), int(round(cy))), int(round(rad)), 0, -1)
        nodes.append({'i': len(nodes), 'center': (cy, cx), 'local_r': local_r,
                      'px': list(zip(ys.tolist(), xs.tolist())), 'kind': 'junction',
                      'arms': [], 'pairs': [], 'pair_scores': [], 'unmatched': [],
                      'bulge': 0.0, 'arm_r': 0.0, 'rad': rad})
    if not nodes:                                                     # 没有节点 = 一整条
        nodes = [{'i': 0, 'center': (float('nan'), float('nan')), 'local_r': r_med,
                  'px': [], 'kind': 'none', 'arms': [], 'pairs': [], 'pair_scores': [],
                  'unmatched': [], 'bulge': 0.0, 'arm_r': r_med, 'rad': 0.0}]

    strips_px = (skel & (keep > 0)).astype(np.uint8)
    n_lab2, lab2 = cv2.connectedComponents(strips_px, 8)
    edges = []
    for i in range(1, n_lab2):
        ys, xs = np.nonzero(lab2 == i)
        pix = list(zip(ys.tolist(), xs.tolist()))
        if len(pix) < min_len:
            continue
        chain = reorder_chain(pix, set())
        chain = split_jumps(chain)
        for seg in chain:
            if len(seg) < min_len:
                continue
            cy, cx = seg[0]
            ty, tx = seg[-1]
            a = attach(nodes, seg[0], dist)
            b = attach(nodes, seg[-1], dist)
            edges.append({'a': a, 'b': b, 'chain': seg, 'kind': 'strip'})
    return nodes, edges


def attach(nodes, end_px, dist):
    """条状段的端点归属哪个节点（最近的、且在它的挖除半径内的）。没有就 None。"""
    best, bestd = None, 1e9
    for n in nodes:
        if n['kind'] == 'none':
            continue
        d = math.hypot(end_px[0] - n['center'][0], end_px[1] - n['center'][1])
        if d < bestd:
            best, bestd = n, d
    if best is not None and bestd <= best['rad'] + max(6.0, 2.5 * best['local_r']):
        return best['i']
    return None


def classify_nodes(nodes, edges, dist, bulge_thr=1.6, pair_cos=0.5, spur_factor=2.0):
    """节点定级：全臂配对 + 鼓包比在 [0.85, bulge_thr] 内 ⇒ 交叉；否则打结/多股。"""
    for e in edges:
        e['stats'] = edge_stats(e['chain'], dist)
    r_med = float(np.median([e['stats']['r_mean'] for e in edges])) if edges else 1.0
    for k, e in enumerate(edges):
        if e['a'] is not None:
            nodes[e['a']]['arms'].append(k)
        if e['b'] is not None:
            nodes[e['b']]['arms'].append(k)
    for n in nodes:
        arms = n['arms']
        if not arms:
            n['cls'] = 'endpoint'
            continue
        arm_r = float(np.mean([edges[k]['stats']['r_mean'] for k in arms]))
        n['arm_r'] = arm_r
        n['bulge'] = n['local_r'] / max(arm_r, 1e-6)
        dirs = {}
        for k in arms:
            e = edges[k]
            end = e['chain'][0] if e['b'] == n['i'] or (e['a'] != n['i'] and e['b'] == n['i']) else e['chain'][-1]
            if e['b'] is not None and e['b'] == n['i'] and e['a'] != n['i']:
                end = e['chain'][-1]
            pick = end if e['chain'].index(end) == 0 else end
            # 用"离节点最远的那个端点"作方向锚：从节点往外看
            far = e['chain'][-1] if math.hypot(e['chain'][-1][0] - n['center'][0],
                                               e['chain'][-1][1] - n['center'][1]) > \
                math.hypot(e['chain'][0][0] - n['center'][0], e['chain'][0][1] - n['center'][1]) \
                else e['chain'][0]
            k2 = min(14, len(e['chain']) - 1)
            idx = -1 if far is e['chain'][-1] else 0
            anchor = e['chain'][idx - k2] if idx == -1 else e['chain'][idx + k2]
            v = np.array([anchor[0] - n['center'][0], anchor[1] - n['center'][1]], dtype=np.float64)
            nv = np.linalg.norm(v)
            dirs[k] = v / nv if nv > 1e-6 else None
        cand = []
        for i in range(len(arms)):
            for j in range(i + 1, len(arms)):
                a, b = arms[i], arms[j]
                if dirs.get(a) is None or dirs.get(b) is None:
                    continue
                cand.append((float(-(dirs[a] @ dirs[b])), a, b))
        cand.sort(reverse=True)
        used = set()
        for sc, a, b in cand:
            if a in used or b in used:
                continue
            used.add(a); used.add(b)
            n['pairs'].append([a, b]); n['pair_scores'].append(sc)
        n['unmatched'] = [k for k in arms if k not in used]
        if len(arms) == 2:
            n['cls'] = 'bend'
        elif (len(arms) % 2 == 0 and not n['unmatched']
              and all(s >= pair_cos for s in n['pair_scores'])
              and 0.85 <= n['bulge'] <= bulge_thr):
            n['cls'] = 'crossing'
        else:
            n['cls'] = 'knot'
    bulge = (dist > bulge_thr * r_med).astype(np.uint8)
    return {'r_med': r_med, 'bulge_raw': bulge}


# ---------------------------------------------------------------- 3. 判据分类


def classify(nodes, edges, dist, bulge_thr=1.6, pair_cos=0.5, spur_factor=2.2):
    for e in edges:
        e['stats'] = edge_stats(e['chain'], dist)
    r_med = float(np.median([e['stats']['r_mean'] for e in edges if e['stats']['length'] > 5])) \
        if edges else 1.0

    inc = {}
    for k, e in enumerate(edges):
        inc.setdefault(e['a'], []).append(k)
        inc.setdefault(e['b'], []).append(k)

    # 毛刺
    for k, e in enumerate(edges):
        for far, near in ((e['b'], e['a']), (e['a'], e['b'])):
            if nodes[far]['kind'] == 'endpoint' and \
                    e['stats']['length'] < spur_factor * max(r_med, e['stats']['r_mean']):
                e['kind'] = 'spur'
                break
        else:
            e['kind'] = 'strip'

    for ni, node in enumerate(nodes):
        cy, cx = node['center']
        y0, y1 = int(max(0, cy - 6)), int(min(dist.shape[0], cy + 7))
        x0, x1 = int(max(0, cx - 6)), int(min(dist.shape[1], cx + 7))
        local_r = float(dist[y0:y1, x0:x1].max()) if y1 > y0 and x1 > x0 else r_med
        arms = [k for k in inc.get(ni, []) if edges[k]['kind'] != 'spur']
        arm_r = float(np.mean([edges[k]['stats']['r_mean'] for k in arms])) if arms else r_med
        node['local_r'], node['arm_r'] = local_r, arm_r
        node['bulge'] = local_r / max(arm_r, 1e-6)
        node['arms'] = arms
        if node['kind'] == 'endpoint' or len(arms) <= 1:
            node['cls'] = 'endpoint'
            node['pairs'], node['pair_scores'], node['unmatched'] = [], [], []
            continue
        if len(arms) == 2:
            # 两条臂 = 拐弯，不是分叉（简化阶段已尽量拼掉；若因丢弃断头边而残留，这里兜住）
            node['cls'] = 'bend'
            node['pairs'], node['pair_scores'], node['unmatched'] = [[arms[0], arms[1]]], [], []
            continue
        dirs = {k: end_dir(edges[k]['chain'] if edges[k]['a'] == ni else edges[k]['chain'][::-1],
                           node['center']) for k in arms}
        cand = []
        for i in range(len(arms)):
            for j in range(i + 1, len(arms)):
                a, b = arms[i], arms[j]
                if dirs[a] is None or dirs[b] is None:
                    continue
                cand.append((float(-(dirs[a] @ dirs[b])), a, b))
        cand.sort(reverse=True)
        pairs, scores, used = [], [], set()
        for sc, a, b in cand:
            if a in used or b in used:
                continue
            used.add(a); used.add(b); pairs.append([a, b]); scores.append(sc)
        node['pairs'], node['pair_scores'] = pairs, scores
        node['unmatched'] = [k for k in arms if k not in used]
        # 交叉还要满足：局部不比单股细（bulge ≥ 0.85），也不比"两根穿过"更鼓（≤ bulge_thr）。
        # 上界是打结/多股重叠的判据；下界挡掉"浅角相接"造成的假交叉（自测里出现过 0.40）。
        node['cls'] = ('crossing'
                       if (len(arms) % 2 == 0 and not node['unmatched']
                           and all(s >= pair_cos for s in scores)
                           and 0.85 <= node['bulge'] <= bulge_thr)
                       else 'knot')
    # 打结常常是一大片：把彼此靠近的打结节点并成一组，方便后面整体特殊处理
    knots = [n for n in nodes if n['cls'] == 'knot']
    group = {}
    for n in knots:
        for m in knots:
            if id(n) == id(m):
                continue
            dy = n['center'][0] - m['center'][0]
            dx = n['center'][1] - m['center'][1]
            if math.hypot(dy, dx) <= 2.5 * max(r_med, 1.0):
                group.setdefault(min(n['i'], m['i']), set()).update({n['i'], m['i']})
    bulge = (dist > bulge_thr * r_med).astype(np.uint8)
    return {'r_med': r_med, 'bulge_raw': bulge, 'knot_groups': {k: sorted(v) for k, v in group.items()}}


# ---------------------------------------------------------------- 4. 输出


def render_outputs(shape, nodes, edges, dist, bulge_raw, strip_grow=1.25, junction_grow=1.35):
    h, w = shape
    strip = np.zeros((h, w), np.uint8)
    junction = np.zeros((h, w), np.uint8)
    overlay = np.zeros((h, w, 3), np.uint8)
    for e in edges:
        pts = np.asarray(e['chain'])[:, ::-1].astype(np.int32).reshape(-1, 1, 2)
        if e['kind'] == 'spur':
            cv2.polylines(overlay, [pts], False, (255, 0, 255), 1)
            continue
        if e['kind'] == 'short':
            cv2.polylines(overlay, [pts], False, (90, 90, 90), 1)
            continue
        cv2.polylines(overlay, [pts], False, (0, 220, 0), 2)
        th = max(1, int(round(e['stats']['r_mean'] * 2 * strip_grow)))
        cv2.polylines(strip, [pts], False, 255, th, cv2.LINE_AA)
    for node in nodes:
        cy, cx = node['center']
        if not (np.isfinite(cy) and np.isfinite(cx)):
            continue                                      # 没有节点的情形（整条都是条状段）
        if node['cls'] == 'endpoint':
            cv2.circle(overlay, (int(cx), int(cy)), 3, (255, 160, 0), -1)
            continue
        if node['cls'] == 'bend':
            cv2.circle(overlay, (int(cx), int(cy)), 2, (200, 200, 200), -1)
            continue
        rad = max(2.0, junction_grow * max(node.get('local_r', 2.0), node.get('arm_r', 2.0)))
        val, col = (1, (0, 220, 255)) if node['cls'] == 'crossing' else (2, (0, 0, 255))
        cv2.circle(junction, (int(cx), int(cy)), int(round(rad)), val, -1)
        cv2.circle(overlay, (int(cx), int(cy)), int(round(rad)), col, 2)
    jd = cv2.dilate((junction > 0).astype(np.uint8) * 255,
                    cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    strip[jd > 0] = 0                                   # 交叉/打结处让位（交给专门处理）
    knot = (junction == 2)
    if bulge_raw is not None and bulge_raw.any():
        cross_dil = cv2.dilate((junction == 1).astype(np.uint8) * 255,
                               cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))) > 0
        knot = knot | ((bulge_raw > 0) & (~cross_dil))
    return strip, junction, knot.astype(np.uint8), overlay


def split_jumps(chain, max_step=4.0):
    """把链里"步长超过 max_step"的位置切开——宁可分成两段，也不要让渲染器在两者之间拉直线
    （拉直线 = 绳子中段凭空消失，实测表现为周期性白洞）。返回若干子链。"""
    out, cur = [], [chain[0]]
    for i in range(1, len(chain)):
        dy = chain[i][0] - chain[i - 1][0]
        dx = chain[i][1] - chain[i - 1][1]
        if math.hypot(dy, dx) > max_step:
            if len(cur) >= 2:
                out.append(cur)
            cur = [chain[i]]
        else:
            cur.append(chain[i])
    if len(cur) >= 2:
        out.append(cur)
    return out


def strip_paths(nodes, edges, dist, spacing=1.0):
    """把条状段转成 rope_texture.render 能吃的 path 结构（点/s/半径/切线）。"""
    out = []
    for e in edges:
        if e['kind'] != 'strip':
            continue
        for ch in split_jumps(e['chain']):
            ch = np.asarray(ch, dtype=np.float64)
            if len(ch) < 4:
                continue
            d = np.linalg.norm(np.diff(ch, axis=0), axis=1)
            s = np.concatenate([[0.0], np.cumsum(d)])
            r = np.array([dist[int(y), int(x)] for y, x in ch])
            r = cv2.GaussianBlur(r.reshape(-1, 1).astype(np.float32), (1, 9), 0).ravel()
            ty, tx = np.gradient(ch[:, 0]), np.gradient(ch[:, 1])
            nrm = np.hypot(ty, tx); nrm[nrm == 0] = 1.0
            out.append({'n': len(s), 'length': float(s[-1]),
                        'radius_mean': float(r.mean()), 'radius_min': float(r.min()),
                        'radius_max': float(r.max()),
                        'points': ch.tolist(), 's': s.tolist(), 'radius': r.tolist(),
                        'tangent': np.stack([ty / nrm, tx / nrm], 1).tolist()})
    out.sort(key=lambda p: -p['length'])
    return out


def analyse(src=None, source='alpha', thr=127, min_area=200, close=5, prune=8, contract=4.0,
            bulge_thr=1.6, pair_cos=0.5, min_edge=12, mask=None):
    """mask 直接给 ndarray(bool/uint8) 时就不读文件（GUI 用画板现场栅格化出来的蒙版走这条路）。"""
    if mask is None:
        mask = clean_mask(mask_from_source(src, source, thr), min_area, close)
    elif mask.dtype != bool:
        mask = mask > 0
    u8 = mask.astype(np.uint8) * 255
    dist = cv2.distanceTransform(u8, cv2.DIST_L2, 5)
    skel = prune_skeleton(skeletonize_mask(mask),
                          prune)
    r_med = float(np.median(dist[skel])) if skel.any() else 2.0
    nodes, edges = components_and_nodes(skel, dist, r_med, min_len=max(6, min_edge // 2))
    info = classify_nodes(nodes, edges, dist, bulge_thr=bulge_thr, pair_cos=pair_cos)
    # 过短的条状段当噪声；节点上没有任何条的算孤立点
    for e in edges:
        if e['stats']['length'] < min_edge:
            e['kind'] = 'short'
    return mask, dist, skel, nodes, edges, info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('src', nargs='?')
    ap.add_argument('--out-dir')
    ap.add_argument('--source', default='alpha', choices=('alpha', 'gray', 'red', 'dark'))
    ap.add_argument('--thr', type=int, default=127)
    ap.add_argument('--min-area', type=int, default=200)
    ap.add_argument('--prune', type=int, default=8)
    ap.add_argument('--contract', type=float, default=4.0, help='短于此长度的边并节点')
    ap.add_argument('--bulge', type=float, default=1.6, help='鼓包比阈值（√2≈1.41 是十字交叉的理论值）')
    ap.add_argument('--pair-cos', type=float, default=0.5)
    ap.add_argument('--min-edge', type=int, default=12)
    ap.add_argument('--selftest', action='store_true')
    a = ap.parse_args()

    if a.selftest:
        return selftest()
    if not (a.src and a.out_dir):
        ap.error('要 src 与 --out-dir（或用 --selftest）')

    mask, dist, skel, nodes, edges, info = analyse(
        a.src, a.source, a.thr, a.min_area, 5, a.prune, a.contract, a.bulge, a.pair_cos, a.min_edge)
    strip, junction, knot, overlay = render_outputs(mask.shape, nodes, edges, dist, info['bulge_raw'])
    os.makedirs(a.out_dir, exist_ok=True)
    cv2.imwrite(os.path.join(a.out_dir, 'strip_mask.png'), strip)
    cv2.imwrite(os.path.join(a.out_dir, 'junction_mask.png'), junction)
    cv2.imwrite(os.path.join(a.out_dir, 'knot_mask.png'), knot * 255)
    cv2.imwrite(os.path.join(a.out_dir, 'overlay.png'), overlay)
    paths = strip_paths(nodes, edges, dist)
    json.dump({'r_med': info['r_med'], 'paths': paths},
              open(os.path.join(a.out_dir, 'strip_paths.json'), 'w', encoding='utf-8'), indent=1)
    json.dump({
        'r_med': info['r_med'],
        'params': {'bulge': a.bulge, 'pair_cos': a.pair_cos, 'prune': a.prune,
                   'contract': a.contract, 'min_edge': a.min_edge},
        'nodes': [{'i': n['i'], 'cls': n['cls'], 'center': list(n['center']),
                   'local_r': n.get('local_r'), 'arm_r': n.get('arm_r'), 'bulge': n.get('bulge'),
                   'pairs': n.get('pairs'), 'pair_scores': n.get('pair_scores'),
                   'unmatched': n.get('unmatched'), 'arms': n.get('arms'),
                   'merged': n.get('merged', 1)} for n in nodes],
        'edges': [{'i': k, 'a': e['a'], 'b': e['b'], 'kind': e['kind'],
                   'length': e['stats']['length'], 'r_mean': e['stats']['r_mean'],
                   'r_cv': e['stats']['r_cv']} for k, e in enumerate(edges)],
    }, open(os.path.join(a.out_dir, 'segments.json'), 'w', encoding='utf-8'), indent=1)

    ik = {}
    for e in edges:
        ik[e['kind']] = ik.get(e['kind'], 0) + 1
    ic = {}
    for n in nodes:
        ic[n['cls']] = ic.get(n['cls'], 0) + 1
    print('半径中位数 %.1f px；边 %s；节点 %s' % (info['r_med'], ik, ic))
    for n in nodes:
        if n['cls'] == 'crossing':
            print('  交叉 @(%.0f,%.0f) 鼓包比 %.2f（理论十字 √2≈1.41）配对分数 %s'
                  % (n['center'][1], n['center'][0], n.get('bulge', 0),
                     ['%.2f' % s for s in n.get('pair_scores', [])]))
        elif n['cls'] == 'knot':
            print('  打结 @(%.0f,%.0f) 鼓包比 %.2f（局部 %.1f / 臂均 %.1f）臂 %d 未配对 %d'
                  % (n['center'][1], n['center'][0], n.get('bulge', 0), n.get('local_r', 0),
                     n.get('arm_r', 0), len(n.get('arms', [])), len(n.get('unmatched', []))))
    print('条状区 %.2f%%  交叉 %.2f%%  打结/鼓包 %.2f%%  条状段 %d 条 → %s'
          % (100 * (strip > 0).mean(), 100 * (junction == 1).mean(),
             100 * (knot > 0).mean(), len(paths), a.out_dir))
    return 0


def selftest() -> int:
    """合成三例，验判据：干净 S 曲线（应 0 交叉 0 打结）/ 十字交叉（1 交叉）/ 三股重叠（打结）。"""
    T = r'G:\ComfyUI_new\agent_work\rope_test'
    os.makedirs(T, exist_ok=True)
    t = np.linspace(0, 1, 300)
    curve = np.stack([80 + t * 440, 300 + 170 * np.sin(t * 2 * np.pi)], 1).astype(np.int32)

    cases = {}
    im = np.zeros((600, 600, 3), np.uint8)
    cv2.polylines(im, [curve.reshape(-1, 1, 2)], False, (255, 255, 255), 26, cv2.LINE_AA)
    cases['clean_strip'] = im

    im = np.zeros((600, 600, 3), np.uint8)
    cv2.line(im, (60, 300), (540, 300), (255, 255, 255), 26, cv2.LINE_AA)
    cv2.line(im, (300, 60), (300, 540), (255, 255, 255), 26, cv2.LINE_AA)
    cases['crossing_X'] = im

    im = np.zeros((600, 600, 3), np.uint8)
    for dx, dy in ((0, 0), (26, 20), (-24, 22)):
        p = (curve + [dx, dy]).astype(np.int32)
        cv2.polylines(im, [p.reshape(-1, 1, 2)], False, (255, 255, 255), 26, cv2.LINE_AA)
    cases['three_strands'] = im

    for name, im in cases.items():
        p = os.path.join(T, 'seg_%s.png' % name)
        cv2.imwrite(p, im)
        mask, dist, skel, nodes, edges, info = analyse(p, 'gray')
        cross = [n for n in nodes if n['cls'] == 'crossing']
        knot = [n for n in nodes if n['cls'] == 'knot']
        strip_len = sum(e['stats']['length'] for e in edges if e['kind'] == 'strip')
        print('%-14s 交叉 %d（鼓包比 %s）  打结 %d（鼓包比 %s）  条状段总长 %.0f px  半径中位 %.1f'
              % (name, len(cross), ['%.2f' % n['bulge'] for n in cross],
                 len(knot), ['%.2f' % n['bulge'] for n in knot], strip_len, info['r_med']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
