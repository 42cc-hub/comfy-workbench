# -*- coding: utf-8 -*-
"""需求单 20261101-job-write-jpg-format：投稿图统一 JPG（q95 4:4:4）。

1) export_assets 增加 fmt（jpg 默认）→ 走 wb_tool export 同口径编码；
2) tm.py job write --format jpg|png（默认 jpg），files[].name 写 .jpg、带 type；
3) publish check 加：投稿图必须是 JPG、>3MB 警告、>8MB 报错，并报总体积；
4) tm.py export --format auto|jpg|png（auto = 跟随已有 job.json）。
"""
import io
import re

TM = r"G:\task_manage\tm.py"
s = io.open(TM, encoding="utf-8").read()
orig = s

# ---------------------------------------------------------------- 1) 导出：加 JPG 编码
old_export = '''def export_assets(task_dir: Path, task_id: str, tokens):
    """把 tokens 指的文件复制到 <task>/uploads_img/<id>_<stem>.<ext>，返回 {token: filename}。"""
    outdir = task_dir / "uploads_img"
    outdir.mkdir(parents=True, exist_ok=True)
    mapping, missing = {}, []
    for tok in tokens:
        src = _asset_file(task_dir, task_id, tok)
        if src is None:
            missing.append(str(tok))
            continue
        tag = str(tok).upper().lstrip("@") if "." not in str(tok) else src.stem
        raw_stem = src.stem
        tag_low = _safe_stem(tag)
        if raw_stem.lower().startswith(tag_low + "_"):
            raw_stem = raw_stem[len(tag_low) + 1:]          # 去掉 `p15_` 这种自带编号
        raw_stem = re.sub(r"^[a-z]{1,2}\\d{2,}_", "", raw_stem, flags=re.I)
        name = f"{tag_low}_{_safe_stem(raw_stem)}{src.suffix.lower()}"
        dst = outdir / name
        if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
            dst.write_bytes(src.read_bytes())
        mapping[str(tok)] = name
    return mapping, missing
'''

new_export = '''def _write_jpg(src: Path, dst: Path, quality=95):
    """按 wb_tool export 的口径转 JPG：RGBA/LA/P 铺白底、quality 95、subsampling 0（4:4:4）。"""
    from PIL import Image as Im
    im = Im.open(src)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Im.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")
    im.save(dst, "JPEG", quality=quality, subsampling=0)
    return dst.stat().st_size


def normalize_format(fmt):
    f = str(fmt or "jpg").strip().lower()
    if f in ("jpg", "jpeg"):
        return "jpg"
    if f == "png":
        return "png"
    sys.exit(f"不支持的格式：{fmt}（只能是 jpg / png）")


def export_assets(task_dir: Path, task_id: str, tokens, fmt="jpg"):
    """把 tokens 指的文件导出到 <task>/uploads_img/<id>_<stem>.<ext>，返回 {token: filename}。

    fmt=jpg（默认，投稿用）：统一转 JPEG q95 4:4:4，单张从 6–7MB 降到 1–2MB；
    fmt=png：原样复制（只当工作资产，投稿不走这条）。"""
    fmt = normalize_format(fmt)
    outdir = task_dir / "uploads_img"
    outdir.mkdir(parents=True, exist_ok=True)
    mapping, missing = {}, []
    for tok in tokens:
        src = _asset_file(task_dir, task_id, tok)
        if src is None:
            missing.append(str(tok))
            continue
        tag = str(tok).upper().lstrip("@") if "." not in str(tok) else src.stem
        raw_stem = src.stem
        tag_low = _safe_stem(tag)
        if raw_stem.lower().startswith(tag_low + "_"):
            raw_stem = raw_stem[len(tag_low) + 1:]          # 去掉 `p15_` 这种自带编号
        raw_stem = re.sub(r"^[a-z]{1,2}\\d{2,}_", "", raw_stem, flags=re.I)
        name = f"{tag_low}_{_safe_stem(raw_stem)}.{fmt}"
        dst = outdir / name
        if fmt == "jpg":
            # 源比产物新就重转，避免拿旧文件去投稿
            if not dst.is_file() or dst.stat().st_mtime < src.stat().st_mtime:
                _write_jpg(src, dst)
        elif not dst.is_file() or dst.stat().st_size != src.stat().st_size:
            dst.write_bytes(src.read_bytes())
        mapping[str(tok)] = name
    return mapping, missing
'''
assert s.count(old_export) == 1, "export_assets 锚点"
s = s.replace(old_export, new_export, 1)

# ---------------------------------------------------------------- 2) cmd_export 支持 --format
old_ce = '''    tokens = args.assets.split(",") if args.assets else tokens
    mapping, missing = export_assets(task_dir, t["task"], tokens)
    info = {"schema": 1, "task": t["task"], "dir": str(task_dir / "uploads_img"),
            "exported": mapping, "missing": missing}
    out(info, args.json, human=f"已导出 {len(mapping)} 张到 {task_dir / 'uploads_img'}"
                               + (f"；缺 {len(missing)}：" + ", ".join(missing) if missing else ""))
    return 0
'''
new_ce = '''    tokens = args.assets.split(",") if args.assets else tokens
    fmt = str(getattr(args, "format", "auto") or "auto").lower()
    if fmt == "auto":
        # 跟随已有 job.json 的扩展名：别把已经填好的投稿材料悄悄换成另一种格式
        names = [str(f.get("name") or "") for f in (job.get("files") or [])]
        fmt = "png" if any(n.lower().endswith(".png") for n in names) else "jpg"
    mapping, missing = export_assets(task_dir, t["task"], tokens, fmt)
    info = {"schema": 1, "task": t["task"], "dir": str(task_dir / "uploads_img"),
            "format": normalize_format(fmt), "exported": mapping, "missing": missing}
    out(info, args.json, human=f"已导出 {len(mapping)} 张 {info['format'].upper()} 到 {task_dir / 'uploads_img'}"
                               + (f"；缺 {len(missing)}：" + ", ".join(missing) if missing else ""))
    return 0
'''
assert s.count(old_ce) == 1, "cmd_export 锚点"
s = s.replace(old_ce, new_ce, 1)

# 上面用到了 job，确保它在该分支始终有值
old_ce_head = '''    if jf.is_file():
        job = read_json_file(jf, {}) or {}
        tokens = list(job.get("images") or [f.get("name") for f in (job.get("files") or [])])
    else:
        tokens = list(load_finals(task_dir)["finals"])'''
new_ce_head = '''    job = read_json_file(jf, {}) or {}
    if jf.is_file():
        tokens = list(job.get("images") or [f.get("name") for f in (job.get("files") or [])])
    else:
        tokens = list(load_finals(task_dir)["finals"])'''
assert s.count(old_ce_head) == 1, "cmd_export 头部锚点"
s = s.replace(old_ce_head, new_ce_head, 1)

# ---------------------------------------------------------------- 3) job write：格式 + type
old_job = '''    # 先把资产导出成真实文件，files[].filename 用真实文件名（桥按 basename 找）
    mapping, missing = export_assets(task_dir, t["task"], images)
    if missing:'''
new_job = '''    # 先把资产导出成真实文件，files[].filename 用真实文件名（桥按 basename 找）
    fmt = normalize_format(getattr(args, "format", "jpg"))
    mapping, missing = export_assets(task_dir, t["task"], images, fmt)
    if missing:'''
assert s.count(old_job) == 1, "job 导出锚点"
s = s.replace(old_job, new_job, 1)

old_entry = '''        file_entries.append({"name": real,
                             "filename": display[i] if display else real,
                             "asset": str(img)})'''
new_entry = '''        file_entries.append({"name": real,
                             "filename": display[i] if display else real,
                             "asset": str(img),
                             "type": "image/jpeg" if fmt == "jpg" else "image/png"})'''
assert s.count(old_entry) == 1, "file_entries 锚点"
s = s.replace(old_entry, new_entry, 1)

old_jobdict = '''        "imgDir": img_dir_value,'''
new_jobdict = '''        "imgDir": img_dir_value,
        "format": fmt,'''
assert s.count(old_jobdict) == 1, "job dict 锚点"
s = s.replace(old_jobdict, new_jobdict, 1)

# ---------------------------------------------------------------- 4) publish check：格式/体积
old_pc = '''    # 硬校验：桥必须能按它的解析规则找到每个 filename
    job_dir = task_dir / "publish" / group
    img_dir_value = job.get("imgDir") or ""
    for f in (job.get("files") or []):
        fetch = f.get("name")
        disp = f.get("filename")
        if not fetch:
            errors.append("files[].name 为空（投稿脚本按 name 取图，必然 404）")
            continue
        if _bridge_resolve(job_dir, fetch, img_dir_value) is None:
            errors.append(f"{fetch}: 投稿脚本 GET /file?name={fetch} 会 404"
                          "（桥翻了 job_dir/upload/uploads_img/imgDir 都没有）")'''
new_pc = '''    # 硬校验：桥必须能按它的解析规则找到每个 filename；同时核格式与体积
    job_dir = task_dir / "publish" / group
    img_dir_value = job.get("imgDir") or ""
    fmt_expect = "jpg" if str(job.get("format") or "jpg").lower() in ("jpg", "jpeg") else "png"
    LIMIT_WARN, LIMIT_ERR = 3 * 1024 * 1024, 8 * 1024 * 1024
    total_bytes = 0
    for f in (job.get("files") or []):
        fetch = f.get("name")
        disp = f.get("filename")
        if not fetch:
            errors.append("files[].name 为空（投稿脚本按 name 取图，必然 404）")
            continue
        path = _bridge_resolve(job_dir, fetch, img_dir_value)
        if path is None:
            errors.append(f"{fetch}: 投稿脚本 GET /file?name={fetch} 会 404"
                          "（桥翻了 job_dir/upload/uploads_img/imgDir 都没有）")
        else:
            ext = Path(path).suffix.lower().lstrip(".")
            if fmt_expect == "jpg" and ext not in ("jpg", "jpeg"):
                errors.append(f"{fetch}: 投稿图必须是 JPG（这张是 {ext or '无扩展名'}）；"
                              "PNG 单张 6–7MB 会让多图上传超时 → tm.py job write --format jpg 重导")
            size = Path(path).stat().st_size
            total_bytes += size
            if size > LIMIT_ERR:
                errors.append(f"{fetch}: {size / 1048576:.1f} MB，超过单张上限 8 MB")
            elif size > LIMIT_WARN:
                warnings.append(f"{fetch}: {size / 1048576:.1f} MB，超过 3 MB（可降质量或长边）")'''
assert s.count(old_pc) == 1, "publish check 锚点"
s = s.replace(old_pc, new_pc, 1)

old_ret = '''    ok = not errors
    return {"schema": 1, "job": str(job_file), "ok": ok, "errors": errors,
            "warnings": warnings, "images": len(images), "tags": len(user_tags) + 1}'''
new_ret = '''    ok = not errors
    return {"schema": 1, "job": str(job_file), "ok": ok, "errors": errors,
            "warnings": warnings, "images": len(images), "tags": len(user_tags) + 1,
            "format": fmt_expect, "total_mb": round(total_bytes / 1048576, 2)}'''
assert s.count(old_ret) == 1, "publish check 返回锚点"
s = s.replace(old_ret, new_ret, 1)

# 人类可读输出加体积
old_human = '''[f"job: {local['job']}", f"图片 {local['images']} 张 / 标签 {local['tags']} 个",'''
new_human = '''[f"job: {local['job']}",
                 f"图片 {local['images']} 张 / 标签 {local['tags']} 个 / "
                 f"{local.get('format', 'jpg').upper()} 共 {local.get('total_mb', 0)} MB",'''
assert s.count(old_human) == 2, "publish check 人类输出锚点 %d" % s.count(old_human)
s = s.replace(old_human, new_human)

# ---------------------------------------------------------------- 5) argparse
old_ap = '''    sp = sub.add_parser("export")
    sp.add_argument("task"); sp.add_argument("--group", default="g1"); sp.add_argument("--assets")'''
new_ap = '''    sp = sub.add_parser("export")
    sp.add_argument("task"); sp.add_argument("--group", default="g1"); sp.add_argument("--assets")
    sp.add_argument("--format", default="auto", choices=["auto", "jpg", "png"],
                    help="导出格式：auto=跟随已有 job.json（默认），jpg=投稿用（q95 4:4:4）")'''
assert s.count(old_ap) == 1, "export parser 锚点"
s = s.replace(old_ap, new_ap, 1)

old_jp = '''    sp.add_argument("--id"); sp.add_argument("--img-dir", dest="img_dir")'''
new_jp = '''    sp.add_argument("--id"); sp.add_argument("--img-dir", dest="img_dir")
    sp.add_argument("--format", default="jpg", choices=["jpg", "png"],
                    help="投稿图格式：jpg（默认，q95 4:4:4，体积小）/ png（仅工作资产）")'''
assert s.count(old_jp) == 1, "job parser 锚点"
s = s.replace(old_jp, new_jp, 1)

assert s != orig
io.open(TM, "w", encoding="utf-8", newline="").write(s)
print("tm.py 已更新")

# ---------------------------------------------------------------- 6) 油猴脚本 MIME
JS = r"G:\task_manage\pipeline\pixiv_uploader.user.js"
j = io.open(JS, encoding="utf-8").read()
old_file = "  out.push(new File([buf], f.filename || f.name, { type: f.type || 'image/png' }));"
new_file = ("  out.push(new File([buf], f.filename || f.name, { type: f.type || mimeOf(f.name) }));")
assert j.count(old_file) == 1, "user.js File 锚点"
j = j.replace(old_file, new_file, 1)

anchor = "async function gm("
helper = '''function mimeOf(name) {
  // 投稿图现在默认是 JPG：File 的 MIME 必须跟着扩展名走，否则 pixiv 那边按 PNG 解析会失败
  const m = /\\.([a-z0-9]+)$/i.exec(String(name || ""));
  const ext = m ? m[1].toLowerCase() : "";
  const table = { jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png",
                  webp: "image/webp", gif: "image/gif" };
  return table[ext] || "image/png";
}

'''
assert j.count(anchor) == 1, "user.js gm 锚点"
j = j.replace(anchor, helper + anchor, 1)
io.open(JS, "w", encoding="utf-8", newline="").write(j)
print("pixiv_uploader.user.js 已更新（按扩展名给 MIME）")
