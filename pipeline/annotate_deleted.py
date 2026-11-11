"""Mark every README line that references a file removed by the tidy pass.

`check_docs.py` exempts a dead reference when the same line says 已删除 (documented
exemption), so this appends that marker instead of deleting the sentence -- the record of
what a figure showed is worth more than the figure.

usage: python annotate_deleted.py <root>
"""
import io
import os
import re
import subprocess
import sys

MARK = "\uff08\u6574\u7406\u65f6\u5df2\u5220\u9664\uff09"


def dead_refs(root):
    out = subprocess.run([sys.executable, os.path.join(root, "pipeline", "check_docs.py")],
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    refs = []
    for line in (out.stdout or "").splitlines():
        m = re.match(r"\s*dead reference: (.+?) -> (.+)$", line)
        if m:
            refs.append((m.group(1).strip(), m.group(2).strip()))
    return refs


def main():
    root = sys.argv[1]
    total = 0
    for target, token in dead_refs(root):
        path = os.path.join(root, target)
        text = io.open(path, encoding="utf-8").read()
        out, hits = [], 0
        for line in text.split("\n"):
            if ("`%s`" % token) in line and MARK not in line:
                line = line.rstrip() + MARK
                hits += 1
            out.append(line)
        if hits:
            io.open(path, "w", encoding="utf-8", newline="").write("\n".join(out))
            print("  %-42s %-46s %d line(s)" % (target, token, hits))
            total += hits
    print("annotated %d line(s)" % total)


if __name__ == "__main__":
    main()
