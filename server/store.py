"""SQLite 是唯一权威；磁盘布局由这里计算，不接受人工声明。

任务目录一旦建立即物理隔离：id 编号（P0001/M0001）在任务内单调、永不复用。
"""
import hashlib
import json
import sqlite3
import re
import shutil
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from config import (DB_PATH, TASK_DIR, TASK_SUBDIRS, THUMB_DIR, THUMB_MAX, TRASH_DIR,
                    GATE_THRESHOLD_DEFAULT)

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
SLUG_RE = re.compile(r"[a-z0-9][a-z0-9_\-]{1,39}")
_ART_SLUG_RE = re.compile(r"[^a-z0-9]+")
_ALLOC = threading.Lock()


class StoreError(Exception):
    pass


@contextmanager
def db():
    import sqlite3
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with db() as conn:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        # 迁移：回收站需要知道文件搬到哪个 trash 目录
        cols = {r[1] for r in conn.execute("PRAGMA table_info(artifacts)").fetchall()}
        if "trash_dir" not in cols:
            conn.execute("ALTER TABLE artifacts ADD COLUMN trash_dir TEXT")


def _row(r):
    return dict(r) if r is not None else None


def _safe_slug(text, limit=64):
    s = _ART_SLUG_RE.sub("_", (text or "").strip().lower()).strip("_")
    return (s[:limit] or "x")


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- tasks

def _write_task_json(root, task_id, slug, title):
    """task.json = 任务的唯一权威描述（可随目录一起搬走）。"""
    payload = {
        "schema": 1,
        "id": task_id,
        "slug": slug,
        "title": title,
        "root": str(Path(root).resolve()),      # 绝对路径：页面把它上传回来就能定位任务
        "created_at": time.time(),
        "dirs": {k: k for k in TASK_SUBDIRS},
    }
    try:
        (Path(root) / "task.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
    return payload


def create_task(slug, title="", root=None):
    """新建任务。root = 用户选择的目录；不给就落在 D:\\dsh_workbench\\state\\tasks。"""
    slug = (slug or "").strip().lower()
    if not SLUG_RE.fullmatch(slug):
        raise StoreError("slug 只能用小写字母/数字/_/-，2..40 字符")
    task_id = f"{slug}_{datetime.now().strftime('%Y%m%d')}"
    if root:
        picked = Path(str(root)).expanduser()
        if not picked.is_absolute():
            raise StoreError(f"root 必须是绝对路径（收到 {root!r}）；相对路径会落到 server 进程的 CWD")
        root_path = picked
    else:
        root_path = config.DEFAULT_TASKS / task_id
    if (root_path / "task.json").exists():
        raise StoreError(f"这个目录里已经有 task.json：{root_path}")
    # 同一天同名 slug 会撞 tasks.id 主键：以前直接抛 sqlite3.IntegrityError → HTTP 500（没有可读原因）
    if get_task_safe(task_id):
        raise StoreError(f"今天已经有同名任务 {task_id}（换 slug，或先删/归档旧任务）")
    try:
        root_path.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        raise StoreError(f"建不了目录：{root_path}（{exc}）")
    for sub in TASK_SUBDIRS:
        (root_path / sub).mkdir(parents=True, exist_ok=True)
    with db() as conn:
        try:
            conn.execute(
                "INSERT INTO tasks (id, slug, title, root_path, created_at) VALUES (?,?,?,?,?)",
                (task_id, slug, title or slug, str(root_path), time.time()),
            )
        except sqlite3.IntegrityError:
            raise StoreError(f"今天已经有同名任务 {task_id}（换 slug，或先删/归档旧任务）")
    _write_task_json(root_path, task_id, slug, title or slug)
    write_status(task_id)
    return get_task(task_id)


def open_task(root):
    """打开一个已有任务的目录（读 task.json，登记/更新索引）。"""
    root_path = Path(root).expanduser().resolve()
    tj = root_path / "task.json"
    if not tj.is_file():
        raise StoreError(f"这个目录里没有 task.json：{root_path}")
    try:
        payload = json.loads(tj.read_text(encoding="utf-8"))
    except Exception as exc:
        raise StoreError(f"task.json 读不动：{exc}")
    task_id = str(payload.get("id") or "").strip()
    if not task_id:
        raise StoreError("task.json 里没有 id")
    for sub in TASK_SUBDIRS:
        (root_path / sub).mkdir(parents=True, exist_ok=True)
    with db() as conn:
        row = conn.execute("SELECT id FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row:
            conn.execute("UPDATE tasks SET root_path=?, title=COALESCE(?, title) WHERE id=?",
                         (str(root_path), payload.get("title"), task_id))
        else:
            conn.execute(
                "INSERT INTO tasks (id, slug, title, root_path, created_at) VALUES (?,?,?,?,?)",
                (task_id, payload.get("slug") or task_id.split("_")[0],
                 payload.get("title") or task_id, str(root_path),
                 float(payload.get("created_at") or time.time())),
            )
    return get_task(task_id)


def get_task(task_id):
    with db() as conn:
        t = _row(conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())
    if not t:
        raise StoreError(f"任务不存在：{task_id}")
    return t


def get_task_safe(task_id):
    """存在返回 task，不存在返回 None（只读探测，不抛异常）。"""
    with db() as conn:
        return _row(conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())


def list_tasks():
    with db() as conn:
        rows = conn.execute("SELECT * FROM tasks ORDER BY created_at DESC").fetchall()
        out = []
        for r in rows:
            t = dict(r)
            t["n_artifacts"] = conn.execute(
                "SELECT COUNT(*) FROM artifacts WHERE task_id=?", (t["id"],)).fetchone()[0]
            t["n_jobs"] = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE task_id=?", (t["id"],)).fetchone()[0]
            out.append(t)
        return out


def task_root(task):
    return Path(task["root_path"])


def _log_path(task_id):
    return task_root(get_task(task_id)) / "log.jsonl"


def append_log(task_id, who, text, level="normal"):
    """往任务目录的 log.jsonl 追加一行；文件超过 2MB 时只保留最后 1000 行。"""
    try:
        path = _log_path(task_id)
    except StoreError:
        return
    row = {"ts": time.time(), "who": who, "level": level, "text": str(text)[:4000]}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        if path.stat().st_size > 2 * 1024 * 1024:
            keep = path.read_text(encoding="utf-8").splitlines()[-1000:]
            path.write_text("\n".join(keep) + "\n", encoding="utf-8")
    except Exception:
        return


def read_log(task_id, limit=300, before=None):
    """读最近 limit 行；给 before(时间戳) 时读更早的一段（用于"加载更多"）。"""
    try:
        path = _log_path(task_id)
        if not path.is_file():
            return []
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return []
    if before:
        keep = []
        for line in lines:
            try:
                row = json.loads(line)
            except Exception:
                continue
            if float(row.get("ts") or 0) < float(before):
                keep.append(line)
        lines = keep
    lines = lines[-limit:]
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def write_status(task_id):
    """status.json 的 workbench 投影：**合并写入 `wb` 块**，绝不覆盖 task_manage 侧的字段。

    2026-11-10 修（跨系统写冲突）：以前这里整份重写，且顶层 `status = db.status`
    （DB 里永远只有 "active"）——于是 task_manage 的 status.json（schema3 的
    `status/groups/log/standards`）只要被 workbench 碰过就被**整份抹掉**，还会把
    "active" 写进 pixiv 侧的状态字段（实测 22 期被覆盖成 active，且人工改完会被再次覆盖）。
    现在：
      · 读现有文件，只更新 `wb` 块，其余字段（schema/task/groups/log/standards/...）原样保留；
      · **不写顶层 `status`**（那是 task_manage 的权威字段，只有一个写者）；
      · 旧投影留下的顶层字段（id/slug/title/status/counts/... 且 note 以「只读投影」开头）顺手清掉。
    """
    try:
        t = get_task(task_id)
    except StoreError:
        return None
    root = task_root(t)
    if not root.exists():
        return None
    with db() as conn:
        n_art = conn.execute(
            "SELECT COUNT(*) FROM artifacts WHERE task_id=?", (task_id,)).fetchone()[0]
        n_job = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE task_id=?", (task_id,)).fetchone()[0]
    path = root / "status.json"
    cur = {}
    if path.exists():
        try:
            cur = json.loads(path.read_text(encoding="utf-8")) or {}
        except Exception:
            cur = {}
    if not isinstance(cur, dict):
        cur = {}
    if str(cur.get("note") or "").startswith("只读投影"):
        # 旧投影整份覆盖过：把它的顶层字段清掉（别和 task_manage 的字段混在一起）
        for k in ("id", "slug", "title", "status", "created_at", "dirs", "counts", "generated_at", "note"):
            cur.pop(k, None)
    # 无论哪种情况，投影专用键都不该留在顶层（混合文件里以前留下的，顺手清掉）
    for k in ("slug", "dirs", "counts", "generated_at"):
        cur.pop(k, None)
    payload = {
        "id": t["id"], "slug": t["slug"], "title": t["title"], "status": t["status"],
        "created_at": t["created_at"],
        "dirs": {k: k for k in TASK_SUBDIRS},
        "counts": {"artifacts": n_art, "jobs": n_job},
        "generated_at": time.time(),
        "note": "workbench 投影（合并写入 wb 块，只读；权威数据在 db.sqlite3；重建：python server/check_state.py）",
    }
    cur["wb"] = payload
    path.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


# ------------------------------------------------------------ artifacts

def _alloc_id(conn, task_id, prefix):
    row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) FROM artifacts WHERE task_id=? AND prefix=?",
        (task_id, prefix)).fetchone()
    seq = row[0] + 1
    return f"{prefix}{seq:02d}", seq


def _make_thumb(path, task_id, art_id):
    from PIL import Image
    try:
        with Image.open(path) as im:
            has_alpha = (im.mode in ("RGBA", "LA")
                         or (im.mode == "P" and "transparency" in im.info))
            im = im.convert("RGBA") if has_alpha else im.convert("RGB")
            im.thumbnail((THUMB_MAX, THUMB_MAX))
            out = THUMB_DIR / task_id
            out.mkdir(parents=True, exist_ok=True)
            im.save(out / f"{art_id}.webp", "WEBP", quality=86)
    except Exception:
        pass


def refresh_artifact_file(uid):
    """文件被外部程序改过（PS 覆盖保存等）后，把 sha/字节数/尺寸/缩略图/侧车 对齐到磁盘现状。

    不新增资产、不改编号；调用方（PS 回读）拿它把副本卡片刷新成编辑后的样子。"""
    a = get_artifact(uid)
    t = get_task(a["task_id"])
    p = task_root(t) / a["rel_path"]
    if not p.is_file():
        raise StoreError(f"文件不在了：{p}")
    data = p.read_bytes()
    sha = _sha256(data)
    w = h = a["w"], a["h"]
    try:
        from PIL import Image
        with Image.open(p) as im:
            w, h = im.size
    except Exception:
        pass
    with db() as conn:
        conn.execute("UPDATE artifacts SET sha256=?, bytes=?, w=?, h=?, mtime=? WHERE uid=?",
                     (sha, len(data), w, h, time.time(), uid))
    _make_thumb(p, a["task_id"], a["id"])
    write_sidecar(uid)
    write_status(a["task_id"])
    return get_artifact(uid)


def thumb_path(task_id, art_id):
    p = THUMB_DIR / task_id / f"{art_id}.webp"
    return p if p.exists() else None


def add_artifact(task_id, data: bytes, filename: str, origin="import",
                 kind="image", prefix="P", label="", parent_uid=None, meta=None):
    t = get_task(task_id)
    root = task_root(t)
    suffix = Path(filename).suffix.lower() or ".png"
    with _ALLOC:
        with db() as conn:
            art_id, seq = _alloc_id(conn, task_id, prefix)
            rel = f"art/{art_id}_{_safe_slug(Path(filename).stem)}{suffix}"
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            sha = _sha256(data)
            w = h = None
            try:
                from PIL import Image
                with Image.open(dest) as im:
                    w, h = im.size
            except Exception:
                pass
            _make_thumb(dest, task_id, art_id)
            uid = f"{task_id}:{art_id}"
            now = time.time()
            conn.execute(
                """INSERT INTO artifacts
                   (uid, id, task_id, kind, prefix, seq, rel_path, sha256, w, h, bytes,
                    mtime, state, origin, parent_uid, label, meta, gate_threshold, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (uid, art_id, task_id, kind, prefix, seq, rel, sha, w, h, len(data),
                 now, "kept", origin, parent_uid, label,
                 json.dumps(meta or {}, ensure_ascii=False),
                 GATE_THRESHOLD_DEFAULT, now),
            )
    write_sidecar(uid)
    write_status(task_id)
    return get_artifact(uid)


def write_sidecar(uid):
    a = get_artifact(uid)
    t = get_task(a["task_id"])
    png = task_root(t) / a["rel_path"]
    # 非图片资产（标注 JSON、文本）本体就是数据：侧车同名会把它整个覆盖掉
    if png.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        return
    side = {
        "uid": a["uid"], "id": a["id"], "task_id": a["task_id"], "kind": a["kind"],
        "origin": a["origin"], "sha256": a["sha256"], "w": a["w"], "h": a["h"],
        "bytes": a["bytes"], "created_at": a["created_at"],
        "parent_uid": a["parent_uid"], "label": a["label"],
        "gate": {"verdict": a["gate_verdict"], "tags": json.loads(a["gate_tags"]),
                 "threshold": a["gate_threshold"], "release": a["gate_release"],
                 "note": a["gate_note"]},
        "meta": json.loads(a["meta"]),
    }
    png.with_suffix(".json").write_text(
        json.dumps(side, ensure_ascii=False, indent=2), encoding="utf-8")


def get_artifact(uid):
    with db() as conn:
        a = _row(conn.execute("SELECT * FROM artifacts WHERE uid=?", (uid,)).fetchone())
    if not a:
        raise StoreError(f"资产不存在：{uid}")
    return a


def artifact_abs_path(art):
    t = get_task(art["task_id"])
    root = task_root(t).resolve()
    p = (root / art["rel_path"]).resolve()
    if not str(p).startswith(str(root)):
        raise StoreError("资产路径越界")
    return p


def list_artifacts(task_id, state="kept"):
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM artifacts WHERE task_id=? AND state=? ORDER BY created_at ASC",
            (task_id, state)).fetchall()
    return [dict(r) for r in rows]


def is_locked(art):
    """资产是否被锁定（meta.locked）：锁定 = 清理不可清、可一次性当交付材料。"""
    try:
        return bool(json.loads(art.get("meta") or "{}").get("locked"))
    except Exception:
        return False


def set_locked(task_id, uids, locked=True):
    """置位/清除 meta.locked，返回 [{uid,id,locked}]。"""
    out = []
    for uid in uids:
        try:
            art = get_artifact(uid)
        except Exception:
            continue
        if art["task_id"] != task_id:
            continue
        try:
            meta = json.loads(art["meta"] or "{}")
        except Exception:
            meta = {}
        if locked:
            meta["locked"] = True
        else:
            meta.pop("locked", None)
        with db() as conn:
            conn.execute("UPDATE artifacts SET meta=? WHERE uid=?",
                         (json.dumps(meta, ensure_ascii=False), uid))
        out.append({"uid": uid, "id": art["id"], "locked": bool(locked)})
    if out:
        write_status(task_id)
    return out


def locked_uids(task_id):
    return [a["uid"] for a in list_artifacts(task_id) if is_locked(a)]


def set_gate(uid, verdict=None, tags=None, threshold=None, release=None, note=None):
    a = get_artifact(uid)
    with db() as conn:
        conn.execute(
            "UPDATE artifacts SET gate_verdict=?, gate_tags=?, gate_threshold=?,"
            " gate_release=?, gate_note=? WHERE uid=?",
            (verdict if verdict is not None else a["gate_verdict"],
             json.dumps(tags, ensure_ascii=False) if tags is not None else a["gate_tags"],
             threshold if threshold is not None else a["gate_threshold"],
             release if release is not None else a["gate_release"],
             note if note is not None else a["gate_note"],
             uid))
    write_sidecar(uid)
    return get_artifact(uid)


# ---------------------------------------------------------------- jobs

def create_job(task_id, title, spec=None, graph_rel_path="", depends_on=None):
    with _ALLOC:
        with db() as conn:
            ids = [r["id"] for r in conn.execute(
                "SELECT id FROM jobs WHERE task_id=?", (task_id,)).fetchall()]
            seq = max([int(i[1:]) for i in ids if i[1:].isdigit()] or [0]) + 1
            job_id = f"J{seq:02d}"
            uid = f"{task_id}:{job_id}"
            pos = conn.execute("SELECT COALESCE(MAX(position), 0) FROM jobs WHERE task_id=?",
                               (task_id,)).fetchone()[0]
            conn.execute(
                """INSERT INTO jobs (uid, id, task_id, title, spec, graph_rel_path,
                   status, position, depends_on, created_at)
                   VALUES (?,?,?,?,?,?,'queued',?,?,?)""",
                (uid, job_id, task_id, title, json.dumps(spec or {}, ensure_ascii=False),
                 graph_rel_path, float(pos + 1), json.dumps(depends_on or []),
                 time.time()))
    write_status(task_id)
    return get_job(uid)


def get_job(uid):
    with db() as conn:
        j = _row(conn.execute("SELECT * FROM jobs WHERE uid=?", (uid,)).fetchone())
    if not j:
        raise StoreError(f"任务项不存在：{uid}")
    return j


def list_jobs(task_id):
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE task_id=? ORDER BY position ASC", (task_id,)).fetchall()
    return [dict(r) for r in rows]


def update_job(uid, **fields):
    if not fields:
        return get_job(uid)
    allowed = {"title", "status", "position", "depends_on", "error",
               "comfy_prompt_id", "progress", "started_at", "finished_at", "spec",
               "graph_rel_path"}
    sets, vals = [], []
    for k, v in fields.items():
        if k not in allowed:
            raise StoreError(f"不可更新字段：{k}")
        sets.append(f"{k}=?")
        vals.append(json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
    vals.append(uid)
    with db() as conn:
        conn.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE uid=?", vals)
    return get_job(uid)


# ------------------------------------------------------------ requests

def create_request(task_id, payload, source="page"):
    with _ALLOC:
        with db() as conn:
            n = conn.execute(
                "SELECT COUNT(*) FROM requests WHERE task_id=?", (task_id,)).fetchone()[0]
            uid = f"{task_id}:R{n + 1:02d}"
            conn.execute(
                "INSERT INTO requests (uid, task_id, source, payload, created_at)"
                " VALUES (?,?,?,?,?)",
                (uid, task_id, source, json.dumps(payload, ensure_ascii=False), time.time()))
    return get_request(uid)


def get_request(uid):
    with db() as conn:
        r = _row(conn.execute("SELECT * FROM requests WHERE uid=?", (uid,)).fetchone())
    if not r:
        raise StoreError(f"请求不存在：{uid}")
    return r


def list_requests(task_id=None, status=None):
    q = "SELECT * FROM requests"
    where, vals = [], []
    if task_id:
        where.append("task_id=?")
        vals.append(task_id)
    if status:
        where.append("status=?")
        vals.append(status)
    if where:
        q += " WHERE " + " AND ".join(where)
    q += " ORDER BY created_at ASC"
    with db() as conn:
        return [dict(r) for r in conn.execute(q, vals).fetchall()]


def claim_request(uid, status="claimed"):
    with db() as conn:
        cur = conn.execute(
            "UPDATE requests SET status=?, claimed_at=? WHERE uid=? AND status='pending'",
            (status, time.time(), uid))
    return cur.rowcount > 0


def claim_next_job():
    """取下一个可跑的任务项：queued、依赖都 done。原子地改成 dispatching。"""
    with _ALLOC:
        with db() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE status='queued' ORDER BY created_at ASC, position ASC"
            ).fetchall()
            for r in rows:
                deps = json.loads(r["depends_on"] or "[]")
                if deps:
                    marks = ",".join("?" * len(deps))
                    n = conn.execute(
                        f"SELECT COUNT(*) FROM jobs WHERE uid IN ({marks}) AND status='done'",
                        deps).fetchone()[0]
                    if n != len(deps):
                        continue
                cur = conn.execute(
                    "UPDATE jobs SET status='dispatching', started_at=? "
                    "WHERE uid=? AND status='queued'", (time.time(), r["uid"]))
                if cur.rowcount:
                    return get_job(r["uid"])
    return None


def find_artifact(task_id, display_id):
    with db() as conn:
        r = conn.execute("SELECT * FROM artifacts WHERE task_id=? AND id=?",
                         (task_id, display_id)).fetchone()
    return _row(r)


def find_artifact_by_job(task_id, job_id, out_index=0):
    uid = f"{task_id}:{job_id}"
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM artifacts WHERE task_id=? ORDER BY created_at ASC",
            (task_id,)).fetchall()
    for r in rows:
        meta = json.loads(r["meta"] or "{}")
        if meta.get("job_uid") == uid and int(meta.get("out_index", -1)) == int(out_index):
            return dict(r)
    return None



# ------------------------------------------------------- inbox / events

def list_pending_requests(task_id=None):
    q = "SELECT * FROM requests WHERE status='pending'"
    vals = []
    if task_id:
        q += " AND task_id=?"
        vals.append(task_id)
    q += " ORDER BY created_at ASC"
    with db() as conn:
        return [dict(r) for r in conn.execute(q, vals).fetchall()]


def finish_request(uid, result=""):
    with db() as conn:
        conn.execute("UPDATE requests SET status='done', result=?, claimed_at=? WHERE uid=?",
                     (result, time.time(), uid))
    return get_request(uid)


def list_events(task_id="", kind=None, limit=80):
    q = "SELECT * FROM events WHERE 1=1"
    vals = []
    if task_id:
        q += " AND task_id=?"
        vals.append(task_id)
    if kind:
        q += " AND kind=?"
        vals.append(kind)
    q += " ORDER BY seq DESC LIMIT ?"
    vals.append(int(limit))
    with db() as conn:
        rows = [dict(r) for r in conn.execute(q, vals).fetchall()]
    return list(reversed(rows))


def context_table(task_id):
    """给 agent 的总览：任务、资产（含 gate 与尺寸）、最近的 job。不含像素。"""
    task = get_task(task_id)
    arts = list_artifacts(task_id)
    table = [{
        "id": a["id"], "w": a["w"], "h": a["h"], "origin": a["origin"],
        "gate": a["gate_verdict"], "release": a["gate_release"],
        "label": a["label"], "parent": a["parent_uid"],
        "created_at": a["created_at"],
    } for a in arts]
    jobs = [{k: j[k] for k in ("id", "title", "status", "progress", "error")}
            for j in list_jobs(task_id)[-20:]]
    return {"task": task, "artifacts": table, "jobs": jobs}


# ------------------------------------------------------------------ kv

def get_meta(key, default=None):
    with db() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    if row is None:
        return default
    try:
        return json.loads(row[0])
    except Exception:
        return row[0]


def set_meta(key, value):
    with db() as conn:
        conn.execute("INSERT INTO meta (key, value) VALUES (?,?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, json.dumps(value, ensure_ascii=False)))
    return value


def reorder_jobs(task_id, ordered_uids):
    """按给定顺序重排队列里还没开始的任务项；运行中的不动。"""
    with db() as conn:
        for index, uid in enumerate(ordered_uids, start=1):
            conn.execute("UPDATE jobs SET position=? WHERE uid=? AND task_id=? "
                         "AND status='queued'", (float(index), uid, task_id))
    return list_jobs(task_id)


# ------------------------------------------------------------------ 清理 / 谱系

def _parents_of(a, by_uid):
    """一个资产的**全部上游**：parent_uid + meta.inputs（合成/拼图/采纳等申报的多输入）。"""
    ps = []
    p = a["parent_uid"]
    if p and p in by_uid:
        ps.append(p)
    try:
        meta = json.loads(a.get("meta") or "{}")
    except Exception:
        meta = {}
    for u in (meta.get("inputs") or []):
        if isinstance(u, str) and u in by_uid and u != a["uid"] and u not in ps:
            ps.append(u)
    return ps


def lineage_maps(task_id):
    """parent/children 两张表，给「清理其它枝干」用（多输入都算父子关系）。"""
    arts = list_artifacts(task_id)
    by_uid = {a["uid"]: a for a in arts}
    children = {}
    for a in arts:
        for p in _parents_of(a, by_uid):
            children.setdefault(p, []).append(a["uid"])
    return arts, by_uid, children


def expand_keep(task_id, keep_uids):
    """保留集合 = 勾选的资产 + 它们依赖的全部上游（递归，含 meta.inputs 多输入）。

    按有向图的"依赖闭包"算，不做向下展开：下游产物是结果，没被勾选就该被清掉。
    勾一个底图只保留它自己和它的来源，不会把派生出来的几十张变体一起留下。"""
    arts, by_uid, children = lineage_maps(task_id)
    keep = set()

    def up(uid, seen=None):
        seen = seen or set()
        if uid in seen:
            return
        seen.add(uid)
        for parent in _parents_of(by_uid[uid], by_uid):
            if parent not in keep:
                keep.add(parent)
                up(parent, seen)

    for uid in (keep_uids or []):
        if uid in by_uid:
            keep.add(uid)
            up(uid)
    return keep, by_uid


def trash_artifacts(task_id, uids, reason="delete"):
    """把资产搬进 agent_work/trash_can/<task>/<时间戳>_<原因>/（文件 + sidecar），
    写 _manifest.json 方便搬回；数据库里把 state 置成 trashed。**不删除内容**。"""
    task = get_task(task_id)
    root = task_root(task)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = TRASH_DIR / task_id / f"{stamp}_{reason}"
    dest.mkdir(parents=True, exist_ok=True)
    moved = []
    for uid in uids:
        try:
            art = get_artifact(uid)
        except StoreError:
            continue
        if art["task_id"] != task_id or art["state"] != "kept":
            continue
        src = root / art["rel_path"]
        if src.exists():
            shutil.copy2(src, dest / src.name)
            src.unlink()
        side = src.with_suffix(".json")
        if side.exists():
            shutil.copy2(side, dest / side.name)
            side.unlink()
        with db() as conn:
            conn.execute("UPDATE artifacts SET state='trashed', trash_dir=? WHERE uid=?",
                         (str(dest), uid))
        moved.append({"uid": uid, "id": art["id"], "rel": art["rel_path"]})
    manifest = {"task": task_id, "at": time.time(), "reason": reason, "items": moved}
    (dest / "_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    write_status(task_id)
    return {"moved": moved, "trash_dir": str(dest)}


def list_trashed(task_id):
    """回收站：state='trashed' 的资产。"""
    with db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM artifacts WHERE task_id=? AND state='trashed' ORDER BY seq DESC",
            (task_id,)).fetchall()]
    return rows


def restore_artifacts(task_id, uids):
    """把资产从 trash_can 搬回来。

    父节点还在图里 → 原样接回它下面；
    父节点也被删了 → parent_uid 置空，回到「游离资产」。"""
    task = get_task(task_id)
    root = task_root(task)
    restored, orphaned = [], []
    for uid in uids:
        try:
            art = get_artifact(uid)
        except StoreError:
            continue
        if art["task_id"] != task_id or art["state"] != "trashed":
            continue
        trash_dir = art["trash_dir"] if "trash_dir" in art.keys() else None
        name = Path(art["rel_path"]).name
        src = Path(trash_dir) / name if trash_dir else None
        if not src or not src.is_file():
            continue
        dest = root / art["rel_path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        side = src.with_suffix(".json")
        if side.is_file():
            shutil.copy2(side, dest.with_suffix(".json"))
        parent_uid = art["parent_uid"]
        parent_ok = False
        if parent_uid:
            try:
                parent_ok = get_artifact(parent_uid)["state"] == "kept"
            except StoreError:
                parent_ok = False
        new_parent = parent_uid if parent_ok else None
        with db() as conn:
            conn.execute("UPDATE artifacts SET state='kept', parent_uid=?, trash_dir=NULL "
                         "WHERE uid=?", (new_parent, uid))
        _make_thumb(dest, task_id, art["id"])
        restored.append({"uid": uid, "id": art["id"], "parent": new_parent,
                         "id_str": f"{task_id}:{art['id']}"})
        if parent_uid and not parent_ok:
            orphaned.append(art["id"])
    write_status(task_id)
    return {"restored": restored, "orphaned": orphaned}


def reap_stuck_jobs():
    """服务重启时，上次还在 running/dispatching 的 job 永远不会有人收尾 —— 标 failed 并留痕。

    同时在 run/jobs.jsonl 追加一行 status=interrupted，方便事后排查"这条为什么没结果"。"""
    import config as _cfg
    import json as _json
    import os as _os
    import time as _time
    rows = []
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status IN ('running','dispatching')").fetchall()
    if not rows:
        return []
    now = _time.time()
    ids = []
    logp = _os.path.join(str(_cfg.RUNTIME_DIR), "jobs.jsonl")
    for r in rows:
        job = _row(r)
        try:
            spec = _json.loads(job["spec"] or "{}")
        except Exception:
            spec = {}
        with db() as conn:
            conn.execute(
                "UPDATE jobs SET status='failed', error=?, finished_at=?, progress=1.0 WHERE uid=?",
                ("服务器重启时中断（原状态 %s）" % job["status"], now, job["uid"]))
        try:
            _os.makedirs(_os.path.dirname(logp), exist_ok=True)
            with open(logp, "a", encoding="utf-8") as fh:
                fh.write(_json.dumps({
                    "at": _time.strftime("%Y-%m-%dT%H:%M:%S%z"), "task": job["task_id"],
                    "id": job["id"], "template": spec.get("template"),
                    "base": spec.get("base"), "steps": spec.get("steps"),
                    "w": spec.get("width"), "h": spec.get("height"),
                    "status": "interrupted", "total": None,
                }, ensure_ascii=False) + "\n")
        except Exception:
            pass
        ids.append(job["id"])
        try:
            events_publish = None      # noqa: F841  事件在启动阶段没人听，跳过
        except Exception:
            pass
    try:
        write_status(rows[0]["task_id"])
    except Exception:
        pass
    return ids


def purge_trashed(task_id, uids):
    """永久清空回收站里的这些资产：删 trash 目录里的副本 + 数据库行。不可恢复。"""
    removed = []
    dirs_of_trash = set()
    for uid in uids:
        try:
            art = get_artifact(uid)
        except StoreError:
            continue
        if art["task_id"] != task_id or art["state"] != "trashed":
            continue
        trash_dir = art["trash_dir"] if "trash_dir" in art.keys() else None
        dirs_of_trash.add(str(trash_dir) if trash_dir else "")
        name = Path(art["rel_path"]).name
        if trash_dir:
            for p in (Path(trash_dir) / name, (Path(trash_dir) / name).with_suffix(".json")):
                if p.is_file():
                    p.unlink()
        with db() as conn:
            conn.execute("DELETE FROM artifacts WHERE uid=?", (uid,))
        removed.append({"uid": uid, "id": art["id"]})
    # 批次目录空了就一起删掉（否则每个批次永远留一个 _manifest.json 空壳）
    for path in {d for d in dirs_of_trash if d}:
        try:
            with db() as conn:
                left = conn.execute("SELECT COUNT(*) FROM artifacts WHERE trash_dir=?",
                                    (path,)).fetchone()[0]
            if left == 0 and Path(path).is_dir():
                shutil.rmtree(path, ignore_errors=True)
        except Exception:
            pass
    write_status(task_id)
    return removed
