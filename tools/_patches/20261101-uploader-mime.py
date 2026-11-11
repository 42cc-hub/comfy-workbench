# -*- coding: utf-8 -*-
"""补丁 2：油猴脚本按扩展名给 File MIME（JPG 投稿）。"""
import io

JS = r"G:\task_manage\pipeline\pixiv_uploader.user.js"
j = io.open(JS, encoding="utf-8").read()

old_file = "  out.push(new File([buf], f.filename || f.name, { type: f.type || 'image/png' }));"
new_file = "  out.push(new File([buf], f.filename || f.name, { type: f.type || mimeOf(f.name) }));"
assert j.count(old_file) == 1, "File 锚点 %d" % j.count(old_file)
j = j.replace(old_file, new_file, 1)

anchor = "function gm(method, url, opts = {}) {"
helper = '''function mimeOf(name) {
  // 投稿图现在默认是 JPG：File 的 MIME 必须跟着扩展名走，否则 pixiv 那边按 PNG 解析会失败
  const m = /\\.([a-z0-9]+)$/i.exec(String(name || ""));
  const ext = m ? m[1].toLowerCase() : "";
  const table = { jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png",
                  webp: "image/webp", gif: "image/gif" };
  return table[ext] || "image/png";
}

'''
assert j.count(anchor) == 1, "gm 锚点 %d" % j.count(anchor)
j = j.replace(anchor, helper + anchor, 1)
io.open(JS, "w", encoding="utf-8", newline="").write(j)
print("user.js: mimeOf + File type 已改")
