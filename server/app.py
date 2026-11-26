"""P1：任务/资产/队列执行 + ComfyUI 生成闭环。agent 桥（P2）与画布（P3）后续接。"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import comfy  # noqa: E402
import comfy_client  # noqa: E402
import annotations  # noqa: E402
import artinfo  # noqa: E402
import config  # noqa: E402
import events  # noqa: E402
import gate  # noqa: E402
import graphs  # noqa: E402
import gpu  # noqa: E402
import runner as runner_mod  # noqa: E402
import store  # noqa: E402
from flask import (Flask, Response, abort, jsonify, render_template,  # noqa: E402
                   request, send_file)

RUNNER = None
OWNER = {"session_id": None, "task_id": None, "at": 0.0}
PS_DIR = config.COMMON_DIR / "ps"
PS_FILE = PS_DIR / "ps_edit.png"
PS_STATE = {"uid": None, "sha": None, "task_id": None, "at": 0.0}


def bind_token():
    """持久绑定 token（第一次调用时生成）。"""
    token = store.get_meta("bind_token")
    if not token:
        import secrets
        token = "wbk_" + secrets.token_hex(6)
        store.set_meta("bind_token", token)
    return token


def bind_payload(task_id=""):
    token = bind_token()
    base = f"http://{config.HOST}:{config.PORT}"
    text = (
        f"工作台：{base}\n"
        f"绑定码：{token}\n"
        f"任务：{task_id or '（默认最新）'}\n\n"
        "用 dsh-comfy-workbench 插件连接：\n"
        f'  wb_attach({{ token: "{token}" }})\n'
        "之后：wb_handoff 领页面提交的需求单（brief_json），wb_run 入队，wb_finish 回话。"
    )
    return {"base": base, "token": token, "task": task_id, "text": text}


def publish_bind_code():
    """把绑定码写到 stdout + agent_work/runtime/bind.json，供自己拉后端的 agent 读取。"""
    code = bind_payload()
    try:
        (config.RUNTIME_DIR / "bind.json").write_text(
            json.dumps(code, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
    bind_file = (config.RUNTIME_DIR / "bind.json")
    print(f"[bind] {code['base']}  token={code['token']}  bind={bind_file}", flush=True)
    print(f"READY base={code['base']} token={code['token']} bind={bind_file}", flush=True)
    return code


def ps_exe():
    """Photoshop 可执行文件；本机没装时返回 None。"""
    import glob
    for pattern in (r"C:\Program Files\Adobe\Adobe Photoshop*\Photoshop.exe",
                    r"C:\Program Files (x86)\Adobe\Adobe Photoshop*\Photoshop.exe",
                    r"G:\Adobe_Photoshop*\Adobe Photoshop*\Photoshop.exe",
                    r"G:\Adobe_Photoshop*\Adobe Photoshop CS6 (64 Bit)\Photoshop.exe"):
        hits = sorted(glob.glob(pattern), key=lambda q: ("64" in q, len(q)))
        if hits:
            return hits[-1]   # 优先 64 位
    return None


_MODELS = {"t": 0.0, "data": None}
_MODELS_LOCK = threading.Lock()


def _models(force=False):
    with _MODELS_LOCK:
        if force or not _MODELS["data"] or time.time() - _MODELS["t"] > 600:
            _MODELS["data"] = {
                "checkpoints": comfy.checkpoints(),
                "unets": comfy.enum("UNETLoader", "unet_name"),
                "vaes": comfy.enum("VAELoader", "vae_name"),
                "clip": comfy.enum("CLIPLoader", "clip_name"),
                "upscalers": comfy.enum("UpscaleModelLoader", "model_name"),
                "loras": comfy.loras(),
            }
            _MODELS["t"] = time.time()
        return _MODELS["data"]


def _gate_artifact(art, threshold=None):
    try:
        result = gate.classify(store.artifact_abs_path(art),
                               threshold or config.GATE_THRESHOLD_DEFAULT)
        return store.set_gate(art["uid"], verdict=result["verdict"], tags=result["tags"],
                              threshold=result["threshold"],
                              note=f"rating={result['rating']}")
    except Exception as e:
        return store.set_gate(art["uid"], verdict="pending",
                              note=f"gate 不可用：{type(e).__name__}: {e}")


def create_app():
    global RUNNER
    config.ensure_base_dirs()
    store.init_db()
    saved = store.get_meta("owner")
    if isinstance(saved, dict) and saved.get("session_id"):
        OWNER.update(saved)
    publish_bind_code()

    app = Flask(
        __name__,
        template_folder=str(config.WEB_DIR / "templates"),
        static_folder=str(config.WEB_DIR / "static"),
        static_url_path="/static",
    )
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024
    # 开发期：模板和静态文件都不许缓存，改完刷新就生效
    app.config["TEMPLATES_AUTO_RELOAD"] = True
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
    app.jinja_env.auto_reload = True
    app.json.ensure_ascii = False

    if RUNNER is None:
        RUNNER = runner_mod.Runner()
        try:
            _reaped = store.reap_stuck_jobs()
            if _reaped:
                print(f"[reap] 上次中断遗留 {len(_reaped)} 个 job 已标 failed：{', '.join(_reaped)}")
        except Exception as e:                   # 不因为收拾残留而起不来
            print(f"[reap] 失败：{type(e).__name__}: {e}")
        RUNNER.start()

    @app.errorhandler(store.StoreError)
    def _store_error(e):
        return jsonify({"ok": False, "error": str(e)}), 400

    @app.errorhandler(graphs.GraphError)
    def _graph_error(e):
        return jsonify({"ok": False, "error": str(e)}), 400

    @app.get("/")
    def index():
        return render_template("index.html", version=config.VERSION, app_name=config.APP_NAME)

    @app.get("/health")
    def health():
        return jsonify({"ok": True, "app": config.APP_NAME, "version": config.VERSION,
                        "tasks": len(store.list_tasks())})

    @app.get("/api/bootstrap")
    def bootstrap():
        return jsonify({
            "ok": True,
            "version": config.VERSION,
            "root": str(config.ROOT),
            "tasks": store.list_tasks(),
            "comfy": comfy.alive(),
        })

    # ------------------------------------------------------- tasks
    @app.after_request
    def _no_store_html(resp):
        """模板改动后浏览器必须重新拿页面（静态资源另有 ?v= 版本号）。"""
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "text/html" in ctype:
            resp.headers["Cache-Control"] = "no-store, must-revalidate"
            resp.headers["Pragma"] = "no-cache"
        return resp

    @app.get("/api/meta/tasks")
    def api_meta_tasks():
        """所有任务概要：给 task_manage 之类的只读消费者。"""
        out = []
        for t in store.list_tasks():
            arts = store.list_artifacts(t["id"])
            jobs = store.list_jobs(t["id"])
            gate = {"ok": 0, "review": 0, "block": 0}
            for art in arts:
                v = (art.get("gate_verdict") or "").lower()
                if v in gate:
                    gate[v] += 1
            latest = max(arts, key=lambda x: x.get("created_at") or 0) if arts else None
            out.append({
                "id": t["id"], "title": t.get("title") or "", "slug": t.get("slug") or "",
                "root_path": t.get("root_path") or "", "status": t.get("status") or "",
                "created_at": t.get("created_at") or 0,
                "n_artifacts": len(arts), "n_jobs": len(jobs), "gate": gate,
                "latest": ({"id": latest["id"], "uid": latest["uid"],
                            "w": latest.get("w"), "h": latest.get("h"),
                            "created_at": latest.get("created_at")} if latest else None),
            })
        return jsonify({"ok": True, "tasks": out,
                        "workbench": {"version": config.VERSION, "base": request.host_url.rstrip("/")}})

    @app.get("/api/meta/tasks/<task_id>/summary")
    def api_meta_task_summary(task_id):
        """单任务概要 + 资产清单（只读）。"""
        t = store.get_task(task_id)
        arts = store.list_artifacts(task_id)
        jobs = store.list_jobs(task_id)
        gate = {"ok": 0, "review": 0, "block": 0}
        rows = []
        for art in arts:
            v = (art.get("gate_verdict") or "").lower()
            if v in gate:
                gate[v] += 1
            try:
                meta = json.loads(art.get("meta") or "{}")
            except Exception:
                meta = {}
            rows.append({
                "id": art["id"], "uid": art["uid"], "kind": art.get("kind") or "",
                "w": art.get("w"), "h": art.get("h"),
                "gate_verdict": art.get("gate_verdict"),
                "gate_release": art.get("gate_release"),
                "parent_uid": art.get("parent_uid"),
                "inputs": [str(x).split(":")[-1] for x in (meta.get("inputs") or [])],
                "locked": bool(meta.get("locked")),
                "rel_path": art.get("rel_path"),
                "created_at": art.get("created_at"),
            })
        return jsonify({"ok": True, "task": {
            "id": t["id"], "title": t.get("title") or "", "root_path": t.get("root_path") or "",
            "created_at": t.get("created_at") or 0, "status": t.get("status") or "",
        }, "n_jobs": len(jobs), "gate": gate, "artifacts": rows,
            "n_locked": sum(1 for r in rows if r["locked"]),
            "workbench": {"version": config.VERSION}})

    @app.post("/api/tasks")
    def api_create_task():
        body = request.get_json(silent=True) or {}
        try:
            task = store.create_task(body.get("slug", ""), body.get("title", ""),
                                     body.get("root"))
        except store.StoreError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        events.publish("task.created", {"task": task}, task["id"])
        events.publish("task.opened", {"task": task}, task["id"])
        return jsonify({"ok": True, "task": task})

    @app.get("/api/tasks/<task_id>")
    def api_task(task_id):
        # 页面每次读任务，就把"当前打开的任务"写回 bind.json，这样 wb_attach() 不传参能绑对
        try:
            code = bind_payload(task_id)
            (config.RUNTIME_DIR / "bind.json").write_text(
                json.dumps(code, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
        task = store.get_task(task_id)
        arts = store.list_artifacts(task_id)
        for a in arts:
            try:
                meta = json.loads(a.get("meta") or "{}")
            except Exception:
                meta = {}
            a["job_uid"] = meta.get("job_uid")   # 双击队列项时用来高亮"输出"
        jobs = store.list_jobs(task_id)
        for j in jobs:
            try:
                spec = json.loads(j.get("spec") or "{}")
            except Exception:
                spec = {}
            init = spec.get("init_image")
            j["input_ref"] = init[1:] if isinstance(init, str) and init.startswith("@") else ""
        return jsonify({
            "ok": True,
            "task": task,
            "artifacts": arts,
            "jobs": jobs,
            "requests": store.list_requests(task_id),
        })

    @app.route("/api/tasks/<task_id>/status/rebuild", methods=["GET", "POST"])
    def api_rebuild_status(task_id):
        store.get_task(task_id)
        return jsonify({"ok": True, "status": store.write_status(task_id)})

    # --------------------------------------------------- artifacts
    @app.post("/api/tasks/<task_id>/import")
    def api_import(task_id):
        store.get_task(task_id)
        files = request.files.getlist("file")
        if not files:
            return jsonify({"ok": False, "error": "没有收到文件"}), 400
        body = request.form
        threshold = float(body["threshold"]) if body.get("threshold") else None
        parent = (body.get("parent") or "").strip()
        parent_uid = None
        if parent.startswith("@"):
            art0 = store.find_artifact(task_id, parent[1:].upper())
            parent_uid = art0["uid"] if art0 else None
        made = []
        for f in files:
            data = f.read()
            if not data:
                continue
            art = store.add_artifact(task_id, data, f.filename or "upload.png",
                                     origin="import", parent_uid=parent_uid,
                                     label=body.get("label") or Path(f.filename or "").stem)
            art = _gate_artifact(art, threshold)
            made.append(art)
            events.publish("artifact.added", {"artifact": art}, task_id)
        return jsonify({"ok": True, "artifacts": made})


    @app.post("/api/tasks/<task_id>/adopt")
    def api_adopt(task_id):
        """agent 把本机已有的图（自制合成 / Blender 渲染 / 下载）收进任务，并可申报父节点。
        path 必须落在项目目录或 agent_work 里。"""
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        raw = (body.get("path") or "").strip()
        src = Path(raw)
        if not raw or not src.is_file():
            return jsonify({"ok": False, "error": f"文件不存在：{raw}"}), 400
        resolved = str(src.resolve()).lower()
        task0 = store.get_task(task_id)
        allowed = [str(Path(config.ROOT).resolve()).lower(),
                   str(Path(config.AGENT_WORK).resolve()).lower(),
                   r"g:\comfyui_new\agent_work",
                   str(Path(task0.get("root_path") or ".").resolve()).lower()]
        if not any(resolved.startswith(x) for x in allowed):
            return jsonify({"ok": False,
                            "error": "只接受这些目录里的文件："
                                     + "、".join(sorted({x for x in allowed if x}))}), 400
        parent = str(body.get("parent") or "").strip()
        parent_uid = None
        if parent:
            ref = parent[1:] if parent.startswith("@") else parent
            art0 = store.find_artifact(task_id, ref.upper())
            if not art0:
                return jsonify({"ok": False, "error": f"父节点不存在：{parent}"}), 400
            parent_uid = art0["uid"]
        art = store.add_artifact(task_id, src.read_bytes(), src.name, origin="adopt",
                                 label=body.get("label") or src.stem,
                                 parent_uid=parent_uid,
                                 meta={"adopt": str(src), "inputs": [u for u in (
                                     (store.find_artifact(task_id, str(x).lstrip("@").upper()) or {}).get("uid")
                                     for x in (body.get("inputs") or [])) if u]})
        art = _gate_artifact(art)
        events.publish("artifact.added", {"artifact": art}, task_id)
        return jsonify({"ok": True, "artifact": art,
                        "parent": parent or None})

    @app.get("/api/art/<path:uid>/path")
    def api_art_path(uid):
        """资产的绝对路径（前端复制到剪贴板、agent 核对用）。"""
        art = store.get_artifact(uid)
        p = store.artifact_abs_path(art)
        info = {"ok": True, "path": str(p), "exists": p.is_file(),
                "id": art["id"], "state": art.get("state") or "kept"}
        # 已删除（进回收站）的资产，文件被搬到 trash_dir 里了：明确给出真实位置，别让调用方以为被覆盖
        if not info["exists"] and art.get("trash_dir"):
            tp = Path(art["trash_dir"]) / Path(art["rel_path"]).name
            info["trash_path"] = str(tp)
            info["trash_exists"] = tp.is_file()
        return jsonify(info)

    @app.post("/api/art/<path:uid>/reveal")
    def api_art_reveal(uid):
        """在资源管理器里选中这个文件。"""
        art = store.get_artifact(uid)
        p = store.artifact_abs_path(art)
        if not p.is_file():
            return jsonify({"ok": False, "error": f"文件不在了：{p}", "path": str(p)}), 404
        if os.name == "nt":
            try:
                subprocess.Popen(["explorer", f"/select,{p}"])
            except Exception as exc:
                return jsonify({"ok": False, "error": f"打不开资源管理器：{exc}", "path": str(p)}), 500
        return jsonify({"ok": True, "path": str(p)})

    @app.get("/api/art/<path:uid>/raw")
    def api_art_raw(uid):
        art = store.get_artifact(uid)
        path = store.artifact_abs_path(art)
        if not path.exists():
            abort(404)
        return send_file(path, max_age=0)

    @app.get("/api/art/<path:uid>/thumb")
    def api_art_thumb(uid):
        art = store.get_artifact(uid)
        path = store.thumb_path(art["task_id"], art["id"])
        if not path:
            return api_art_raw(uid)
        return send_file(path, max_age=0)

    @app.post("/api/art/<path:uid>/gate")
    def api_art_gate(uid):
        body = request.get_json(silent=True) or {}
        release = body.get("release", "none")
        if release not in ("none", "human_ok", "human_block"):
            return jsonify({"ok": False, "error": "release 取值非法"}), 400
        art = store.set_gate(uid, threshold=body.get("threshold"),
                             release=release, note=body.get("note", ""))
        events.publish("artifact.gate", {"artifact": art}, art["task_id"])
        return jsonify({"ok": True, "artifact": art})

    @app.post("/api/art/<path:uid>/regate")
    def api_art_regate(uid):
        body = request.get_json(silent=True) or {}
        art = _gate_artifact(store.get_artifact(uid), body.get("threshold"))
        events.publish("artifact.gate", {"artifact": art}, art["task_id"])
        return jsonify({"ok": True, "artifact": art})

    # ------------------------------------------------------- jobs
    @app.post("/api/tasks/<task_id>/jobs")
    def api_create_job(task_id):
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        spec = body.get("spec") or {}
        # 入队前体检：模板/引擎规则/MOSS 布局 JSON —— 有问题立刻 400，而不是等派发失败
        try:
            check = graphs.validate_spec(spec.get("template", ""), spec)
        except graphs.GraphError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        count = max(1, min(int(body.get("count") or 1), 32))     # 批量抽卡上限 32
        base_seed = spec.get("seed")
        made = []
        for i in range(count):
            one = dict(spec)
            if count > 1:
                if isinstance(base_seed, int) and base_seed >= 0:
                    one["seed"] = base_seed + i            # 连号：可复现
                else:
                    one["seed"] = -1                       # 随机
            deps = [f"{task_id}:{d}" for d in runner_mod.deps_from_spec(one)]
            title = body.get("title") or one.get("template", "job")
            if count > 1:
                title = f"{title} #{i + 1}"
            job = store.create_job(task_id, title, one, depends_on=deps)
            events.publish("job.queued", {"uid": job["uid"], "id": job["id"],
                                          "title": job["title"]}, task_id)
            made.append(job)
        extra = {"engine": check.get("engine"), "prompt_format": check.get("prompt_format")}
        if check.get("warnings"):
            extra["warnings"] = check["warnings"]
        if count == 1:
            return jsonify({"ok": True, "job": made[0], **extra})
        return jsonify({"ok": True, "jobs": made, "count": len(made), **extra})

    @app.post("/api/jobs/<path:uid>/cancel")
    def api_cancel_job(uid):
        job = store.get_job(uid)
        if job["status"] == "queued":
            store.update_job(uid, status="cancelled", finished_at=time.time())
        else:
            RUNNER.cancel(uid)
        events.publish("job.cancelling", {"uid": uid}, job["task_id"])
        return jsonify({"ok": True, "job": store.get_job(uid)})

    @app.post("/api/tasks/<task_id>/jobs/order")
    def api_reorder_jobs(task_id):
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        uids = body.get("uids") or []
        if not isinstance(uids, list):
            return jsonify({"ok": False, "error": "uids 要给数组"}), 400
        jobs = store.reorder_jobs(task_id, uids)
        events.publish("job.reordered", {"uids": uids}, task_id)
        return jsonify({"ok": True, "jobs": jobs})

    @app.get("/api/templates")
    def api_templates():
        return jsonify({"ok": True, "templates": graphs.list_templates()})

    @app.get("/api/models")
    def api_models():
        try:
            return jsonify({"ok": True, "models": _models(request.args.get("refresh") == "1")})
        except Exception as e:
            return jsonify({"ok": False, "error": f"{type(e).__name__}: {e}"}), 502

    # -------------------------------------------------------- comfy
    @app.get("/api/comfy/info")
    def api_comfy_info():
        alive = comfy.alive()
        if not alive["ok"]:
            return jsonify({"ok": False, "comfy": alive})
        return jsonify({"ok": True, "comfy": alive, "queue": comfy.queue()})

    @app.post("/api/comfy/free")
    def api_comfy_free():
        return jsonify({"ok": True, "result": comfy_client.free()})

    @app.post("/api/comfy/interrupt")
    def api_comfy_interrupt():
        comfy_client.interrupt()
        return jsonify({"ok": True})

    @app.get("/api/comfy/queue")
    def api_comfy_queue():
        return jsonify({"ok": True, "queue": comfy_client.queue(),
                        "worker_current": RUNNER.current if RUNNER else None})

    @app.get("/api/check")
    def api_check():
        import check_state
        return jsonify({"ok": True, "report": check_state.run_check()})

    # ------------------------------------------------------- canvas / ps
    @app.post("/api/tasks/<task_id>/canvas")
    def api_canvas_save(task_id):
        store.get_task(task_id)
        f = request.files.get("file")
        if not f:
            return jsonify({"ok": False, "error": "没有收到图片"}), 400
        kind = request.form.get("kind", "mask")
        base_uid = request.form.get("base_uid") or None
        prefix = "M" if kind == "mask" else "P"
        art = store.add_artifact(
            task_id, f.read(), f.filename or f"{kind}.png",
            origin="canvas", prefix=prefix, label=request.form.get("label", kind),
            parent_uid=base_uid,
            meta={"canvas": {"kind": kind, "base_uid": base_uid,
                             "note": request.form.get("note", "")}})
        if kind == "mask":
            # 蒙版是数据不是画面，不过语义闸门
            art = store.set_gate(art["uid"], verdict="OK", note="mask：蒙版不是画面")
        else:
            art = _gate_artifact(art)
        events.publish("artifact.added", {"artifact": art}, task_id)
        return jsonify({"ok": True, "artifact": art})

    @app.get("/api/ps/status")
    def api_ps_status():
        exe = ps_exe()
        return jsonify({"ok": True, "installed": exe is not None, "exe": exe,
                        "file": str(PS_FILE) if PS_FILE.exists() else "",
                        "locked_uid": PS_STATE.get("uid")})

    @app.post("/api/ps/open")
    def api_ps_open():
        """先建一个下游副本节点，再用 Photoshop 打开这个副本（人在副本上覆盖保存）。"""
        body = request.get_json(silent=True) or {}
        art = store.get_artifact(body["uid"])
        if art["kind"] == "annotation" or art["id"].startswith("M"):
            return jsonify({"ok": False, "error": "只有图片能用 PS 打开；蒙版和标注不提供 PS 编辑"}), 400
        src = store.artifact_abs_path(art)
        copy = store.add_artifact(
            art["task_id"], src.read_bytes(), f"{art['id']}_ps.png",
            origin="ps-copy", prefix="C", label=f"{art['id']} 副本(PS)",
            parent_uid=art["uid"], meta={"ps_copy_of": art["id"]})
        copy = _gate_artifact(copy)
        events.publish("artifact.added", {"artifact": copy}, art["task_id"])
        path = store.artifact_abs_path(copy)
        PS_STATE.update({"uid": copy["uid"], "path": str(path),
                         "sha": __import__("hashlib").sha256(path.read_bytes()).hexdigest(),
                         "task_id": art["task_id"], "at": time.time()})
        exe = ps_exe()
        if exe:
            import subprocess
            subprocess.Popen([exe, str(path)])
            return jsonify({"ok": True, "installed": True, "uid": copy["uid"],
                            "id": copy["id"], "path": str(path),
                            "note": f"已建副本 {copy['id']} 并用 Photoshop 打开；覆盖保存后回页面点「读回」。"})
        return jsonify({"ok": True, "installed": False, "uid": copy["uid"], "id": copy["id"],
                        "path": str(path),
                        "note": f"没找到 Photoshop；副本 {copy['id']} 已生成，可用别的编辑器改。"})

    @app.post("/api/ps/check")
    def api_ps_check():
        """检查 PS 副本是否被覆盖保存；变了就从副本生成一个新的下游节点。"""
        uid = PS_STATE.get("uid")
        path = PS_STATE.get("path")
        if not uid or not path or not Path(path).is_file():
            return jsonify({"ok": False, "error": "还没有打开过的文件"})
        p = Path(path)
        sha = __import__("hashlib").sha256(p.read_bytes()).hexdigest()
        if sha == PS_STATE.get("sha"):
            return jsonify({"ok": True, "changed": False, "note": "副本还没变化"})
        # 副本被覆盖保存了：先把副本这一行（sha/尺寸/缩略图）对齐到磁盘，再生成回读节点，
        # 否则资产图里 C## 的缩略图永远停在打开 PS 之前那张
        try:
            src = store.refresh_artifact_file(uid)
        except Exception:
            src = store.get_artifact(uid)
        new = store.add_artifact(src["task_id"], p.read_bytes(), f"{src['id']}_psedit.png",
                                 origin="ps-readback", prefix="P",
                                 label=f"{src['id']} PS 回读", parent_uid=uid,
                                 meta={"from_ps_copy": src["id"]})
        new = _gate_artifact(new)
        events.publish("artifact.added", {"artifact": new}, src["task_id"])
        PS_STATE["sha"] = sha
        return jsonify({"ok": True, "changed": True, "artifact": new, "copy": src})

    @app.get("/api/art/<path:uid>/info")
    def api_art_info(uid):
        """右击资产信息卡：谱系 + 来源 job + 蒙版/标注摘要（纯 CPU）。"""
        try:
            return jsonify(artinfo.build(uid))
        except store.StoreError as e:
            return jsonify({"ok": False, "error": str(e)}), 404
        except Exception as e:
            return jsonify({"ok": False, "error": f"{type(e).__name__}: {e}"}), 500

    @app.post("/api/art/<path:uid>/refresh")
    def api_art_refresh(uid):
        """文件被外部程序改过（PS 覆盖保存 / 别的编辑器）：把这一行的 sha/尺寸/缩略图对齐磁盘。"""
        art = store.get_artifact(uid)
        if art["kind"] != "image":
            return jsonify({"ok": False, "error": "只有图片需要刷缩略图"}), 400
        art = store.refresh_artifact_file(uid)
        events.publish("artifact.added", {"artifact": art}, art["task_id"])
        return jsonify({"ok": True, "artifact": art})

    @app.post("/api/tasks/<task_id>/artifacts/refresh-thumbs")
    def api_task_refresh_thumbs(task_id):
        """手动把本期资产图里的图片（kept）的 sha/尺寸/缩略图对齐磁盘现状。

        只刷 kept：回收站里的行文件可能已被清空（purge 删文件），刷它们只会报一堆
        "文件不在了"，而回收站缩略图仍是最后已知的样子。"""
        store.get_task(task_id)
        arts = store.list_artifacts(task_id, state="kept")
        refreshed, skipped, errors = 0, 0, []
        for a in arts:
            if a["kind"] != "image":
                skipped += 1
                continue
            try:
                store.refresh_artifact_file(a["uid"])
                refreshed += 1
            except Exception as e:
                errors.append(f"{a['id']}: {e}")
        return jsonify({"ok": True, "total": len(arts), "refreshed": refreshed,
                        "skipped": skipped, "errors": errors})

    @app.post("/api/ps/reveal")
    def api_ps_reveal():
        import subprocess
        PS_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", "/select,", str(PS_FILE)])
        return jsonify({"ok": True, "path": str(PS_FILE)})

    # ------------------------------------------------------- tools
    @app.get("/api/tools")
    def api_tools():
        import skilltools
        return jsonify({"ok": True, "tools": skilltools.list_tools()})

    @app.post("/api/tasks/<task_id>/tools/<name>")
    def api_run_tool(task_id, name):
        import skilltools
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        try:
            result = skilltools.run_tool(task_id, name, body.get("args") or body)
        except skilltools.ToolError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        for art in result.get("artifacts") or []:
            events.publish("artifact.added", {"artifact": art}, task_id)
        return jsonify({
            "ok": True, "text": result.get("text", ""), "data": result.get("data", {}),
            "seconds": result.get("seconds", 0),
            "artifacts": [{k: a[k] for k in ("id", "uid", "w", "h", "gate_verdict")}
                          for a in result.get("artifacts") or []],
        })

    # -------------------------------------------------- human canvas（复用 dsh-man-in-loop 的 editor）
    @app.get("/canvas-editor")
    def canvas_editor_page():
        return send_file(config.WEB_DIR / "static" / "human_canvas.html", max_age=0)

    @app.get("/api/canvas/task")
    def api_canvas_task():
        """画布要什么就给什么：底图 + 涂鸦 + 蒙版 + 标注，四样各自最多一个（页面上校验），
        这里负责拼成一份 seed（图层 / 点边 / 涂鸦图 / 备注）。"""
        task_id = request.args.get("task") or OWNER.get("task_id") or ""
        uid = request.args.get("uid") or ""          # 底图
        ann_uid = request.args.get("ann") or ""      # 标注 A##
        mask_uid = request.args.get("mask") or ""    # 蒙版 M##
        doodle_uid = request.args.get("doodle") or ""  # 涂鸦 D##
        seed_layers, vector, notes, ann_id, doodle_url = [], {"nodes": [], "edges": []}, "", "", ""

        if ann_uid:
            try:
                ann_art = store.get_artifact(ann_uid)
            except store.StoreError:
                return jsonify({"task": task_id, "image": None, "seed": None,
                                "error": f"标注不存在：{ann_uid}"})
            if ann_art["kind"] != "annotation":
                return jsonify({"task": task_id, "image": None, "seed": None,
                                "error": f"{ann_art['id']} 不是标注（kind={ann_art['kind']}）"})
            try:
                data = annotations.load(ann_art)
            except Exception as e:
                return jsonify({"task": task_id, "image": None, "seed": None,
                                "error": f"标注文件读不了：{e}"})
            task_id = task_id or ann_art["task_id"]
            uid = uid or data.get("image_uid") or ann_art.get("parent_uid") or ""
            vector = {"nodes": (data.get("vector") or {}).get("nodes") or [],
                      "edges": (data.get("vector") or {}).get("edges") or []}
            notes = data.get("notes") or ""
            ann_id = ann_art["id"]
            for L in (data.get("raster") or {}).get("layers") or []:
                a_id = L.get("artifact")
                seed_layers.append({
                    "name": L.get("name") or L.get("id") or "图层",
                    "label": L.get("label") or "",
                    "color": L.get("color") or "#ff5050",
                    "opacity": L.get("opacity", 1),
                    "visible": L.get("visible", True) is not False,
                    "png": f"/api/art/{ann_art['task_id']}:{a_id}/raw" if a_id else "",
                })

        if mask_uid:
            try:
                m = store.get_artifact(mask_uid)
            except store.StoreError:
                m = None
            if m:
                # 单独勾的蒙版：当成一层（全不改原图，只是带进画布让它可编辑）
                seed_layers.append({"name": f"{m['id']} 蒙版", "label": m["id"],
                                    "color": "#3ad1ff", "opacity": 1, "visible": True,
                                    "png": f"/api/art/{m['uid']}/raw"})

        if doodle_uid:
            try:
                d = store.get_artifact(doodle_uid)
            except store.StoreError:
                d = None
            if d:
                doodle_url = f"/api/art/{d['uid']}/raw"

        if not task_id:
            return jsonify({"task": None, "image": None, "seed": None})
        art = None
        if uid:
            try:
                art = store.get_artifact(uid)
            except store.StoreError:
                art = None
        if art is None and not ann_id:
            arts = [a for a in store.list_artifacts(task_id)
                    if not a["id"].startswith("M") and a["kind"] != "annotation"]
            art = arts[-1] if arts else None
        if art is None and not ann_id:
            return jsonify({"task": task_id, "image": None, "seed": None})
        return jsonify({
            "task": task_id,
            "image": f"/api/art/{art['uid']}/raw" if art else "",
            "seed": {"nodes": vector["nodes"], "edges": vector["edges"],
                     "layers": seed_layers},
            "annotation": ann_id,
            "notes": notes,
            "doodle": doodle_url,
        })

    @app.post("/api/canvas/submit")
    def api_canvas_submit():
        import base64
        body = request.get_json(silent=True) or {}
        task_id = body.get("task") or request.args.get("task") or OWNER.get("task_id")
        uid = request.args.get("uid") or ""
        if not task_id:
            return jsonify({"ok": False, "error": "没有 task"}), 400
        store.get_task(task_id)

        made = []
        layers_meta = []
        for layer in (body.get("raster") or {}).get("layers") or []:
            png = layer.get("png") or ""
            meta = {k: layer.get(k) for k in ("id", "name", "label", "color",
                                              "opacity", "visible")}
            layers_meta.append(meta)
            if not png.startswith("data:image/png;base64,"):
                continue
            raw = base64.b64decode(png.split(",", 1)[1])
            # 空白图层：全透明 PNG 压缩后也有 1KB 左右（PNG 头+字典），不能按字节数判，
            # 直接解 alpha 看有没有笔迹。
            try:
                import io
                from PIL import Image
                with Image.open(io.BytesIO(raw)) as im:
                    if im.mode not in ("RGBA", "LA"):
                        im = im.convert("RGBA")
                    if im.getchannel("A").getbbox() is None:
                        continue
            except Exception:
                if len(raw) < 200:
                    continue
            label = layer.get("label") or layer.get("name") or layer.get("id") or "layer"
            art = store.add_artifact(
                task_id, raw, f"layer_{layer.get('id')}.png",
                origin="human-canvas", prefix="M", label=label,
                parent_uid=uid or None,
                meta={"human_canvas": meta})
            art = store.set_gate(art["uid"], verdict="OK", note="human-canvas 图层蒙版")
            meta["artifact"] = art["id"]          # 下次从标注读回时靠它找回这层蒙版
            events.publish("artifact.added", {"artifact": art}, task_id)
            made.append(art)

        # 涂鸦：人用笔刷画的图，当作品存（P####），不是蒙版
        doodle_art = None
        doodle = body.get("doodle") or ""
        if isinstance(doodle, str) and doodle.startswith("data:image/png;base64,"):
            try:
                raw = base64.b64decode(doodle.split(",", 1)[1])
                import io as _io
                from PIL import Image as _Im
                with _Im.open(_io.BytesIO(raw)) as _im:
                    if _im.convert("RGBA").getchannel("A").getbbox() is not None:
                        doodle_art = store.add_artifact(
                            task_id, raw, f"doodle_{int(time.time())}.png",
                            origin="human-canvas", prefix="D", label="画布涂鸦",
                            parent_uid=uid or None, meta={"canvas": {"kind": "doodle"}})
                        doodle_art = _gate_artifact(doodle_art)
                        events.publish("artifact.added", {"artifact": doodle_art}, task_id)
            except Exception:
                doodle_art = None

        annotation = annotations.build(
            task_id, uid, body.get("size"), body.get("vector") or {},
            notes=body.get("notes", ""), layers=layers_meta,
            artifacts=[a["id"] for a in made], tool="human-canvas")
        # 空标注（没点/边、没备注）不建资产，免得每次只画个蒙版都多出一个 A####
        if not annotations.has_content(annotation):
            events.publish("canvas.submitted",
                           {"artifacts": [a["id"] for a in made], "annotation": None}, task_id)
            return jsonify({"ok": True, "layers": len(made),
                            "nodes": 0, "edges": 0, "annotation": None,
                            "annotation_artifact": None, "doodle_artifact": None,
                            "artifacts": [a["id"] for a in made]})
        # 标注本身也登记成资产（A####），这样它在「Canvas 产出」里看得见、也能被谱系清理覆盖
        try:
            ann_art = annotations.register(task_id, annotation, uid or None)
            ann_rel = json.loads(ann_art.get("meta") or "{}").get("annotation", "")
        except Exception:
            ann_art, ann_rel = None, ""
        events.publish("canvas.submitted",
                       {"artifacts": [a["id"] for a in made],
                        "annotation": ann_rel}, task_id)
        return jsonify({"ok": True, "layers": len(made),
                        "nodes": len(annotation["vector"]["nodes"]),
                        "edges": len(annotation["vector"]["edges"]),
                        "annotation": ann_rel,
                        "annotation_artifact": ann_art["id"] if ann_art else None,
                        "doodle_artifact": doodle_art["id"] if doodle_art else None,
                        "artifacts": [a["id"] for a in made]})

    # --------------------------------------------------- 清理（进 trash_can）
    @app.post("/api/tasks/<task_id>/collage")
    def api_collage(task_id):
        """把选中的 N 张图拼成一张（按外接正方形最小的列数），作为它们的下游节点。"""
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        uids = [u for u in (body.get("uids") or []) if isinstance(u, str)]
        if len(uids) < 2:
            return jsonify({"ok": False, "error": "至少选两张图"}), 400
        import io as _io
        from PIL import Image as _Im
        arts = [store.get_artifact(u) for u in uids]
        ims = []
        for art in arts:
            try:
                ims.append((_Im.open(store.artifact_abs_path(art)).convert("RGBA"), art))
            except Exception:
                continue
        if len(ims) < 2:
            return jsonify({"ok": False, "error": "可用的图不足两张"}), 400
        gap = max(0, int(body.get("gap") or 12))
        H = min(max(im.size[1] for im, _a in ims), 1600)
        scaled = [(im.resize((max(1, round(im.width * H / im.height)), H), _Im.LANCZOS), a)
                  for im, a in ims]
        n = len(scaled)
        best = None
        for cols in range(1, n + 1):
            rows = (n + cols - 1) // cols
            col_w = []
            for c in range(cols):
                ws = [scaled[i][0].width for i in range(n) if i % cols == c]
                col_w.append(max(ws) if ws else 0)
            W = sum(col_w) + gap * (cols + 1)
            Hh = rows * H + gap * (rows + 1)
            m = max(W, Hh)
            if best is None or m < best[0]:
                best = (m, cols, rows, W, Hh, col_w)
        _m, cols, rows, W, Hh, col_w = best
        canvas = _Im.new("RGBA", (W, Hh), (255, 255, 255, 255))
        i = 0
        for r in range(rows):
            y = gap + r * (H + gap)
            x = gap
            for c in range(cols):
                if i >= n:
                    break
                im = scaled[i][0]
                canvas.alpha_composite(im, (x + (col_w[c] - im.width) // 2, y))
                x += col_w[c] + gap
                i += 1
        buf = _io.BytesIO()
        canvas.convert("RGB").save(buf, "PNG")
        art = store.add_artifact(task_id, buf.getvalue(), "collage.png", origin="collage",
                                 prefix="P", label=f"拼图 {n} 张",
                                 parent_uid=arts[0]["uid"],
                                 meta={"inputs": [a["uid"] for a in arts]})
        art = _gate_artifact(art)
        events.publish("artifact.added", {"artifact": art}, task_id)
        return jsonify({"ok": True, "artifact": art, "size": [W, Hh], "cols": cols, "rows": rows})

    @app.post("/api/tasks/<task_id>/merge-doodle")
    def api_merge_doodle(task_id):
        """一张图 + 一个涂鸦 → 涂鸦按原比例叠到图上，生成新图（两者都记为上游）。"""
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        uids = [u for u in (body.get("uids") or []) if isinstance(u, str)]
        if len(uids) != 2:
            return jsonify({"ok": False, "error": "要正好选两个：一张图 + 一个涂鸦"}), 400
        arts = [store.get_artifact(u) for u in uids]

        def is_doodle(a):
            if a.get("prefix") == "D":
                return True
            try:
                return ((json.loads(a.get("meta") or "{}").get("canvas") or {}).get("kind") == "doodle")
            except Exception:
                return False

        doodles = [a for a in arts if is_doodle(a)]
        bases = [a for a in arts if not is_doodle(a) and a.get("kind") == "image"]
        if len(doodles) != 1 or len(bases) != 1:
            return jsonify({"ok": False,
                            "error": "需要一张图（P##/C##）+ 一个涂鸦（D##）"}), 400
        base, doodle = bases[0], doodles[0]
        import io as _io
        from PIL import Image as _Im
        try:
            canvas = _Im.open(store.artifact_abs_path(base)).convert("RGBA")
            layer = _Im.open(store.artifact_abs_path(doodle)).convert("RGBA")
        except Exception as e:
            return jsonify({"ok": False, "error": f"读图失败：{e}"}), 400
        if layer.size != canvas.size:                       # 涂鸦画布和底图尺寸不一致时按底图拉伸
            layer = layer.resize(canvas.size, _Im.LANCZOS)
        canvas.alpha_composite(layer)
        buf = _io.BytesIO()
        canvas.convert("RGB").save(buf, "PNG")
        art = store.add_artifact(task_id, buf.getvalue(), "merge_doodle.png",
                                 origin="merge-doodle", prefix="P",
                                 label=f"{base['id']}+{doodle['id']} 合并",
                                 parent_uid=base["uid"],
                                 meta={"inputs": [base["uid"], doodle["uid"]],
                                       "merged_from": [base["id"], doodle["id"]]})
        art = _gate_artifact(art)
        events.publish("artifact.added", {"artifact": art}, task_id)
        return jsonify({"ok": True, "artifact": art, "size": list(canvas.size)})

    @app.post("/api/tasks/<task_id>/artifacts/relink")
    def api_relink(task_id):
        """改资产的上游关系，会做环检测。

        支持三种写法（可组合）：
          parent: "P14" | ""         —— 替换/清空**主父节点**（parent_uid）
          inputs: ["P14","M02"]      —— 整体重设上游列表（meta.inputs）
          add_inputs: ["P14"]        —— **追加**上游（连线用；不动已有上游）
          remove_inputs: ["P14"]     —— 移除某个上游
        局部重绘这种「原图 + mask」的产物就靠 add_inputs 攒出多个父级。"""
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        art = store.get_artifact(body.get("uid") or "")
        if not art or art["task_id"] != task_id:
            return jsonify({"ok": False, "error": "没有这个资产"}), 404
        arts, by_uid, children = store.lineage_maps(task_id)

        def descendants(root):
            seen, stack = set(), [root]
            while stack:
                for kid in children.get(stack.pop(), []):
                    if kid not in seen:
                        seen.add(kid)
                        stack.append(kid)
            return seen

        new_parent = art["parent_uid"]
        parent = body.get("parent")
        if parent is not None:
            if parent == "":
                new_parent = None
            else:
                p_art = store.find_artifact(task_id, str(parent).lstrip("@").upper())
                if not p_art:
                    return jsonify({"ok": False, "error": f"父节点不存在：{parent}"}), 400
                if p_art["uid"] == art["uid"] or p_art["uid"] in descendants(art["uid"]):
                    return jsonify({"ok": False, "error": "会形成环，拒绝"}), 400
                new_parent = p_art["uid"]
        meta = {}
        try:
            meta = json.loads(art["meta"] or "{}")
        except Exception:
            meta = {}
        blocked = descendants(art["uid"])

        def resolve(ref, what="上游"):
            a = store.find_artifact(task_id, str(ref).lstrip("@").upper())
            if not a:
                raise ValueError(f"{what}不存在：{ref}")
            if a["uid"] == art["uid"] or a["uid"] in blocked:
                raise ValueError(f"{what} {a['id']} 会造成环，拒绝")
            return a["uid"]

        if body.get("inputs") is not None:
            uids = []
            for ref in body["inputs"]:
                a = store.find_artifact(task_id, str(ref).lstrip("@").upper())
                if a and a["uid"] != art["uid"] and a["uid"] not in uids:
                    uids.append(a["uid"])
            meta["inputs"] = uids
        if body.get("add_inputs"):
            # 追加：连线就是这条 —— 已有上游一律保留（多父级）
            uids = list(meta.get("inputs") or [])
            try:
                for ref in body["add_inputs"]:
                    uid = resolve(ref)
                    if uid not in uids:
                        uids.append(uid)
            except ValueError as e:
                return jsonify({"ok": False, "error": str(e)}), 400
            meta["inputs"] = uids
        if body.get("remove_inputs"):
            drop = set()
            try:
                for ref in body["remove_inputs"]:
                    drop.add(resolve(ref, "要移除的上游"))
            except ValueError as e:
                return jsonify({"ok": False, "error": str(e)}), 400
            meta["inputs"] = [u for u in (meta.get("inputs") or []) if u not in drop]
        with store.db() as conn:
            conn.execute("UPDATE artifacts SET parent_uid=?, meta=? WHERE uid=?",
                         (new_parent, json.dumps(meta, ensure_ascii=False), art["uid"]))
        try:
            store.write_status(task_id)
        except Exception:
            pass
        events.publish("artifact.updated", {"uid": art["uid"]}, task_id)
        return jsonify({"ok": True, "artifact": store.get_artifact(art["uid"])})

    @app.post("/api/tasks/open-json")
    def api_open_task_json():
        """上传一个 task.json（浏览器只给内容、不给路径），用它里面的 root 打开任务目录。"""
        upload = request.files.get("file")
        if upload is None:
            return jsonify({"ok": False, "error": "没收到文件"}), 400
        try:
            payload = json.loads(upload.read().decode("utf-8"))
        except Exception as exc:
            return jsonify({"ok": False, "error": f"task.json 解析失败：{exc}"}), 400
        root = str(payload.get("root") or "").strip()
        if not root:
            return jsonify({"ok": False, "error": "这个 task.json 里没有 root 字段（旧格式），请用目录浏览器打开"}), 400
        try:
            task = store.open_task(root)
        except store.StoreError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        events.publish("tasks.changed", {"id": task["id"]}, task["id"])
        events.publish("task.opened", {"task": task}, task["id"])
        return jsonify({"ok": True, "task": task})

    @app.post("/api/tasks/open")
    def api_open_task():
        """打开一个已存在的任务目录（读它里面的 task.json）。"""
        body = request.get_json(silent=True) or {}
        path = (body.get("path") or "").strip()
        if not path:
            return jsonify({"ok": False, "error": "要给 path"}), 400
        try:
            task = store.open_task(path)
        except store.StoreError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        events.publish("tasks.changed", {"id": task["id"]}, task["id"])
        events.publish("task.opened", {"task": task}, task["id"])
        return jsonify({"ok": True, "task": task})

    FOLDER_PS = r"""
Add-Type -AssemblyName System.Windows.Forms | Out-Null
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = '选择任务目录（会在里面写 task.json，并建 art/canvas/wf）'
$d.ShowNewFolderButton = $true
if ($d.ShowDialog() -eq 'OK') { Write-Output $d.SelectedPath }
"""

    FILE_PS = r"""
Add-Type -AssemblyName System.Windows.Forms | Out-Null
$d = New-Object System.Windows.Forms.OpenFileDialog
$d.Title = '选择 task.json'
$d.Filter = 'task.json|task.json|所有文件|*.*'
if ($d.ShowDialog() -eq 'OK') { Write-Output $d.FileName }
"""

    @app.post("/api/fs/pick")
    def api_fs_pick():
        """在本机弹出原生 Windows 对话框（后端执行），返回用户选中的路径。"""
        body = request.get_json(silent=True) or {}
        kind = (body.get("kind") or "folder").lower()
        # 先确认这个进程有交互桌面（后台/服务方式启动时是没有的，对话框弹不出来但会挂住）
        try:
            probe = subprocess.run(["powershell", "-NoProfile", "-Command",
                                    "[System.Environment]::UserInteractive"],
                                   capture_output=True, text=True, timeout=15)
            interactive = (probe.stdout or "").strip().lower().startswith("true")
        except Exception:
            interactive = False
        if not interactive:
            return jsonify({"ok": False, "fallback": True,
                            "error": "服务进程没有交互桌面，弹不出系统对话框"})
        script = FOLDER_PS if kind == "folder" else FILE_PS
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", script],
                                 capture_output=True, text=True, timeout=12)
        except subprocess.TimeoutExpired:
            return jsonify({"ok": False, "fallback": True,
                            "error": "系统对话框没能在 12 秒内出现（服务没有可见桌面）"})
        except Exception as exc:
            return jsonify({"ok": False, "error": f"弹不出对话框：{exc}"}), 500
        lines = [x.strip() for x in (out.stdout or "").splitlines() if x.strip()]
        if not lines:
            return jsonify({"ok": False, "error": "已取消", "cancelled": True})
        return jsonify({"ok": True, "path": lines[-1]})

    @app.get("/api/fs/list")
    def api_fs_list():
        """服务端目录浏览器：列出某个目录下的子目录（并标出哪个目录里已有 task.json）。"""
        import string as _string
        from pathlib import Path as _P
        raw = (request.args.get("path") or "").strip()
        if not raw:
            # 只枚举本地/可移动盘：网络盘、光驱在枚举时会阻塞好几秒（"点打开就卡住"的元凶）
            import ctypes

            def _drv_type(letter):
                try:
                    return ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:\\")
                except Exception:
                    return 0

            drives = [f"{d}:\\" for d in _string.ascii_uppercase
                      if _drv_type(d) in (2, 3)]
            return jsonify({"ok": True, "path": "", "parent": None, "has_task": False,
                            "dirs": [{"name": d, "path": d, "has_task": False} for d in drives]})

        p = _P(raw).expanduser()
        if not p.is_dir():
            return jsonify({"ok": False, "error": f"不是目录：{raw}"}), 400
        dirs = []
        try:
            for child in sorted(p.iterdir(), key=lambda x: x.name.lower()):
                if not child.is_dir() or child.name.startswith("."):
                    continue
                dirs.append({"name": child.name, "path": str(child),
                             "has_task": (child / "task.json").is_file()})
        except PermissionError:
            return jsonify({"ok": False, "error": "没有权限"}), 403
        parent = str(p.parent) if p.parent != p else None
        return jsonify({"ok": True, "path": str(p), "parent": parent,
                        "has_task": (p / "task.json").is_file(), "dirs": dirs[:500]})

    @app.post("/api/tasks/<task_id>/reveal")
    def api_reveal_task(task_id):
        """在文件资源管理器里打开当前任务目录（本机操作）。"""
        task = store.get_task(task_id)
        root = store.task_root(task)
        if not root.exists():
            return jsonify({"ok": False, "error": "任务目录不存在"}), 400
        try:
            import os
            if hasattr(os, "startfile"):
                os.startfile(str(root))          # Windows：直接弹资源管理器
            else:
                import subprocess
                subprocess.Popen(["explorer", str(root)])
        except Exception as e:
            return jsonify({"ok": False, "error": f"打开失败：{e}"}), 500
        return jsonify({"ok": True, "path": str(root)})

    @app.get("/api/tasks/<task_id>/trash")
    def api_trash_list(task_id):
        store.get_task(task_id)
        return jsonify({"ok": True, "artifacts": store.list_trashed(task_id)})

    @app.post("/api/tasks/<task_id>/trash/purge")
    def api_trash_purge(task_id):
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        uids = [u for u in (body.get("uids") or []) if isinstance(u, str)]
        if not uids:
            return jsonify({"ok": False, "error": "没有选中要清空的资产"}), 400
        removed = store.purge_trashed(task_id, uids)
        return jsonify({"ok": True, "removed": len(removed),
                        "ids": [r["id"] for r in removed]})

    @app.post("/api/tasks/<task_id>/restore")
    def api_restore(task_id):
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        uids = [u for u in (body.get("uids") or []) if isinstance(u, str)]
        if not uids:
            return jsonify({"ok": False, "error": "没有选中要还原的资产"}), 400
        res = store.restore_artifacts(task_id, uids)
        events.publish("artifacts.restored",
                       {"ids": [r["id"] for r in res["restored"]],
                        "orphaned": res["orphaned"]}, task_id)
        return jsonify({"ok": True, "restored": len(res["restored"]),
                        "ids": [r["id"] for r in res["restored"]],
                        "orphaned": res["orphaned"]})

    @app.post("/api/tasks/<task_id>/artifacts/lock")
    def api_artifacts_lock(task_id):
        """锁定/解锁勾选的资产：锁定的资产「清理其它枝干」不会动，也可以一键当交付材料。"""
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        uids = [u for u in (body.get("uids") or []) if isinstance(u, str)]
        if not uids:
            return jsonify({"ok": False, "error": "没有选中资产"}), 400
        locked = bool(body.get("locked", True))
        rows = store.set_locked(task_id, uids, locked)
        events.publish("artifacts.locked",
                       {"ids": [r["id"] for r in rows], "locked": locked}, task_id)
        return jsonify({"ok": True, "locked": locked,
                        "ids": [r["id"] for r in rows],
                        "locked_total": len(store.locked_uids(task_id))})

    @app.post("/api/tasks/<task_id>/artifacts/delete")
    def api_artifacts_delete(task_id):
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        uids = [u for u in (body.get("uids") or []) if isinstance(u, str)]
        if not uids:
            return jsonify({"ok": False, "error": "没有选中资产"}), 400
        force = bool(body.get("force"))
        protected = [] if force else [u for u in uids
                                      if store.is_locked(store.get_artifact(u))]
        todo = [u for u in uids if u not in protected]
        res = store.trash_artifacts(task_id, todo, reason="delete") if todo else {
            "moved": [], "trash_dir": ""}
        if res["moved"]:
            events.publish("artifacts.trashed",
                           {"ids": [m["id"] for m in res["moved"]], "reason": "delete"}, task_id)
        return jsonify({"ok": True, "moved": len(res["moved"]),
                        "ids": [m["id"] for m in res["moved"]],
                        "skipped_locked": [store.get_artifact(u)["id"] for u in protected],
                        "trash_dir": res["trash_dir"]})

    @app.post("/api/tasks/<task_id>/artifacts/prune")
    def api_artifacts_prune(task_id):
        """保留勾选的资产 + 它们的祖先/后代 + 所有锁定的资产，其余移进 trash_can。

        锁定的资产视为"保留根"：它们自己和它们的上游都不会被清掉。dry_run 只报数。
        """
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        keep_uids = [u for u in (body.get("keep") or []) if isinstance(u, str)]
        if not keep_uids:
            return jsonify({"ok": False, "error": "先勾选要保留的资产"}), 400
        locked = store.locked_uids(task_id)
        keep, by_uid = store.expand_keep(task_id, list(dict.fromkeys(keep_uids + locked)))
        drop = [u for u in by_uid if u not in keep]
        if body.get("dry_run"):
            return jsonify({"ok": True, "dry_run": True,
                            "locked_kept": len(locked),
                            "keep": len(keep), "drop": len(drop),
                            "drop_uids": drop,
                            "drop_ids": sorted(by_uid[u]["id"] for u in drop)[:80]})
        res = store.trash_artifacts(task_id, drop, reason="prune")
        events.publish("artifacts.trashed",
                       {"ids": [m["id"] for m in res["moved"]], "reason": "prune"}, task_id)
        return jsonify({"ok": True, "locked_kept": len(locked),
                        "keep": len(keep), "moved": len(res["moved"]),
                        "ids": [m["id"] for m in res["moved"]],
                        "trash_dir": res["trash_dir"]})

    @app.delete("/api/tasks/<task_id>")
    def api_delete_task(task_id):
        """删掉任务记录与关联行（jobs/artifacts/requests/events/canvas）。

        只动数据库与运行时目录（thumbs/trash/agent），**不删任务目录**——目录归调用方
        （tm.py task delete 会先移进 _archive，保证可还原）。
        """
        task = store.get_task(task_id)
        with store.db() as conn:
            counts = {}
            for table in ("events", "canvas_sessions", "requests", "jobs", "artifacts"):
                counts[table] = conn.execute(
                    f"DELETE FROM {table} WHERE task_id=?", (task_id,)).rowcount
            counts["tasks"] = conn.execute(
                "DELETE FROM tasks WHERE id=?", (task_id,)).rowcount
        import shutil
        removed_dirs = []
        for sub in ("thumbs", "trash", "agent"):
            path = config.RUNTIME_DIR / sub / task_id
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
                removed_dirs.append(str(path))
        events.publish("task.deleted", {"task_id": task_id, "root": task.get("root_path")}, "")
        return jsonify({"ok": True, "task_id": task_id, "deleted_rows": counts,
                        "removed_dirs": removed_dirs})

    # -------------------------------------------------- agent bridge
    @app.post("/api/tasks/<task_id>/requests")
    def api_create_request(task_id):
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        brief = body.get("brief") or {}
        payload = {
            "kind": body.get("kind", "task"),
            "title": body.get("title", ""),
            "text": body.get("text", ""),
            "brief": brief,
            "spec": body.get("spec") or {},
            "refs": body.get("refs") or [],
        }
        if not payload["text"] and brief:
            # 给 agent 一段直接能读的话，省得它自己拼字段
            bits = []
            if brief.get("template") and brief["template"] != "auto":
                bits.append(f"模板={brief['template']}")
            if brief.get("model") and brief["model"] != "auto":
                bits.append(f"模型={brief['model']}")
            if brief.get("aspect") and brief["aspect"] != "auto":
                bits.append(f"比例={brief['aspect']}")
            if brief.get("long_edge") and brief["long_edge"] != "auto":
                bits.append(f"长边={brief['long_edge']}")
            dn = brief.get("denoise")
            bits.append("denoise=自动" if dn is None else f"denoise={dn}")
            payload["text"] = (
                f"【全局需求】{brief.get('global') or '（没填）'}\n"
                f"【本步说明】{brief.get('step') or '（没填）'}\n"
                f"【指定】{' · '.join(bits)}"
            )
        req = store.create_request(task_id, payload, source=body.get("source", "page"))
        events.publish("request.created", {"request": req}, task_id)
        return jsonify({"ok": True, "request": req})

    @app.get("/api/tasks/<task_id>/requests")
    def api_list_requests(task_id):
        return jsonify({"ok": True, "requests": store.list_requests(task_id)})

    @app.post("/api/tasks/<task_id>/chat")
    def api_chat(task_id):
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        text = (body.get("text") or "").strip()
        if not text:
            raise store.StoreError("消息为空")
        req = store.create_request(task_id, {"kind": "chat", "text": text, "title": "页面消息"},
                                   source="chat")
        events.publish("request.created", {"request": req}, task_id)
        return jsonify({"ok": True, "request": req})

    @app.get("/api/tasks/<task_id>/log")
    def api_get_log(task_id):
        store.get_task(task_id)
        limit = min(1000, max(1, int(request.args.get("limit") or 300)))
        before = request.args.get("before", type=float)
        return jsonify({"ok": True, "lines": store.read_log(task_id, limit, before)})

    @app.post("/api/tasks/<task_id>/log")
    def api_post_log(task_id):
        store.get_task(task_id)
        body = request.get_json(silent=True) or {}
        text = str(body.get("text") or "").strip()
        if text:
            store.append_log(task_id, body.get("who") or "sys", text,
                             body.get("level") or "normal")
        return jsonify({"ok": True})

    @app.get("/api/stats/jobs")
    def api_stats_jobs():
        """任务耗时统计（只读）：按模板/权重聚合、排队等待、最慢 N 个。"""
        import statistics
        with store.db() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT id, task_id, title, status, spec, created_at, started_at, finished_at "
                "FROM jobs ORDER BY created_at").fetchall()]
        groups, waits, execs, recs = {}, [], [], []
        for r in rows:
            if not (r.get("started_at") and r.get("finished_at")):
                continue
            try:
                spec = json.loads(r.get("spec") or "{}")
            except Exception:
                spec = {}
            exec_s = r["finished_at"] - r["started_at"]
            wait_s = r["started_at"] - r["created_at"]
            key = f'{spec.get("template") or "?"}|{(spec.get("base") or "?").split(chr(92))[-1]}'
            groups.setdefault(key, []).append(exec_s)
            waits.append(wait_s)
            execs.append(exec_s)
            recs.append({"id": r["id"], "task": r["task_id"], "title": (r.get("title") or "")[:60],
                         "exec": round(exec_s, 2), "wait": round(wait_s, 2),
                         "template": spec.get("template"), "base": spec.get("base"),
                         "steps": spec.get("steps")})

        def pct(vals, p):
            if not vals:
                return 0
            v = sorted(vals)
            k = max(0, min(len(v) - 1, int(round((p / 100) * (len(v) - 1)))))
            return round(v[k], 2)

        agg = [{"key": k, "n": len(v), "median": round(statistics.median(v), 2), "p90": pct(v, 90),
                "max": round(max(v), 2)}
               for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))]
        return jsonify({"ok": True, "n": len(execs),
                        "exec": {"median": round(statistics.median(execs), 2) if execs else 0,
                                 "p90": pct(execs, 90), "max": round(max(execs), 2) if execs else 0},
                        "wait": {"median": round(statistics.median(waits), 2) if waits else 0,
                                 "p90": pct(waits, 90)},
                        "groups": agg,
                        "slowest": sorted(recs, key=lambda x: -x["exec"])[
                            : min(50, max(1, int(request.args.get("top") or 10)))]})

    @app.get("/api/tasks/<task_id>/messages")
    def api_messages(task_id):
        rows = store.list_events(task_id, kind="agent.say", limit=50)
        return jsonify({"ok": True, "messages": [
            {"ts": r["ts"], "text": (json.loads(r["payload"]) or {}).get("text", ""),
             "level": (json.loads(r["payload"]) or {}).get("level", "normal")} for r in rows]})

    @app.get("/api/bind")
    def api_bind():
        code = bind_payload(request.args.get("task") or (OWNER.get("task_id") or ""))
        try:                                    # 页面一调接口就把"当前任务"写回 bind.json
            (config.RUNTIME_DIR / "bind.json").write_text(
                json.dumps(code, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
        return jsonify({"ok": True, **code})

    @app.post("/internal/owner")
    def internal_owner():
        body = request.get_json(silent=True) or {}
        token = body.get("token")
        if token and token != bind_token():
            return jsonify({"ok": False, "error": "绑定码不匹配（粘错工作台了？）"}), 403
        OWNER["session_id"] = body.get("session_id")
        OWNER["task_id"] = body.get("task_id") or body.get("task")
        OWNER["at"] = time.time()
        store.set_meta("owner", dict(OWNER))
        events.publish("agent.attach", {"session_id": OWNER["session_id"],
                                        "task_id": OWNER["task_id"]}, OWNER["task_id"] or "")
        return jsonify({"ok": True, "owner": OWNER})

    @app.get("/internal/pending")
    def internal_pending():
        task_id = request.args.get("task") or OWNER.get("task_id")
        rows = store.list_pending_requests(task_id)
        out = []
        for r in rows:
            p = json.loads(r["payload"] or "{}")
            out.append({"uid": r["uid"], "task_id": r["task_id"],
                        "kind": p.get("kind", ""), "title": p.get("title", ""),
                        "created_at": r["created_at"]})
        return jsonify({"ok": True, "owner": OWNER, "pending": out})

    @app.get("/internal/wait")
    def internal_wait():
        """通用等待：阻塞到「有 job 结束」或「有人提交新请求」或超时。

        since 传上一次返回的 since；返回 events（job / request）与新的 since。
        agent 用它代替死盯某一个 job —— 排完任务就能回去接需求。
        """
        try:
            wait = float(request.args.get("wait", 60))
        except (TypeError, ValueError):
            wait = 60.0
        wait = max(0.0, min(wait, 600.0))
        task_id = request.args.get("task") or OWNER.get("task_id")
        if not task_id:
            return jsonify({"ok": False, "error": "还没有绑定任务"}), 400
        # 闹钟轮询只要 job 事件：请求事件由 /internal/pending 单独推，不能让轮询把
        # 请求的游标"消费"掉——否则 agent 之后调 wb_wait 时 since 已越过这条请求，会盲等满超时。
        no_requests = str(request.args.get("no_requests") or "").lower() in ("1", "true", "yes")
        try:
            since = float(request.args.get("since") or 0)
        except (TypeError, ValueError):
            since = 0.0
        deadline = time.time() + wait
        scan_now = time.time()
        while True:
            evs = []
            arts = store.list_artifacts(task_id)
            for j in store.list_jobs(task_id):
                fin = j.get("finished_at") or 0
                if j["status"] not in ("done", "failed", "cancelled") or fin <= since:
                    continue
                mine = []
                for a in arts:
                    try:
                        meta = json.loads(a.get("meta") or "{}")
                    except Exception:
                        meta = {}
                    if meta.get("job_uid") == j["uid"]:
                        mine.append({"uid": a["uid"], "id": a["id"],
                                     "w": a["w"], "h": a["h"], "label": a.get("label") or ""})
                evs.append({"kind": "job", "uid": j["uid"], "id": j["id"], "status": j["status"],
                            "error": j.get("error") or "", "title": j.get("title") or "",
                            "finished_at": fin, "artifacts": mine})
            if not no_requests:
                for r in store.list_pending_requests(task_id):
                    cr = r.get("created_at") or 0
                    if cr <= since:
                        continue
                    p = json.loads(r.get("payload") or "{}")
                    evs.append({"kind": "request", "uid": r["uid"], "title": p.get("title", ""),
                                "req_kind": p.get("kind", ""), "created_at": cr})
            if evs:
                evs.sort(key=lambda e: e.get("finished_at") or e.get("created_at") or 0)
                cursor = max([since] + [e.get("finished_at") or e.get("created_at") or 0 for e in evs])
                return jsonify({"ok": True, "since": cursor, "events": evs})
            if time.time() >= deadline:
                # 超时没有事件 = 什么都没消费，游标原地不动（推进会把等待期间到达的事件吞掉）
                return jsonify({"ok": True, "since": since, "events": []})
            time.sleep(0.4)

    @app.get("/internal/handoff")
    def internal_handoff():
        wait = min(float(request.args.get("wait", 60)), 300)
        task_id = request.args.get("task") or OWNER.get("task_id")
        deadline = time.time() + wait
        while True:
            rows = store.list_pending_requests(task_id)
            if rows:
                r = rows[0]
                if store.claim_request(r["uid"]):
                    events.publish("request.claimed", {"uid": r["uid"]}, r["task_id"])
                    return jsonify({"ok": True, "request": store.get_request(r["uid"])})
            if time.time() > deadline:
                return jsonify({"ok": True, "request": None})
            time.sleep(0.5)

    @app.post("/internal/finish")
    def internal_finish():
        body = request.get_json(silent=True) or {}
        req = store.finish_request(body["uid"], body.get("result", ""))
        events.publish("request.done", {"uid": req["uid"], "result": req["result"]},
                       req["task_id"])
        return jsonify({"ok": True, "request": req})

    @app.post("/internal/say")
    def internal_say():
        body = request.get_json(silent=True) or {}
        ev = events.publish("agent.say",
                            {"text": body.get("text", ""), "level": body.get("level", "normal")},
                            body.get("task_id", ""))
        try:
            store.append_log(body.get("task_id", ""), "agent",
                             body.get("text", ""), body.get("level", "normal"))
        except Exception:
            pass
        return jsonify({"ok": True, "seq": ev["seq"]})

    @app.get("/internal/context")
    def internal_context():
        task_id = request.args.get("task") or OWNER.get("task_id")
        if not task_id:
            return jsonify({"ok": False, "error": "还没有绑定任务"}), 400
        ctx = store.context_table(task_id)
        ctx["ok"] = True
        ctx["owner"] = OWNER
        ctx["templates"] = graphs.list_templates()
        return jsonify(ctx)

    # ---------------------------------------------------------- gpu
    @app.get("/api/gpu/history")
    def api_gpu_history():
        try:
            seconds = float(request.args.get("seconds") or gpu.WINDOW)
        except ValueError:
            seconds = gpu.WINDOW
        seconds = min(float(gpu.WINDOW), max(10.0, seconds))
        return jsonify({"ok": True, **gpu.history(seconds)})

    # ------------------------------------------------------- events
    @app.get("/api/events")
    def api_events():
        q = events.subscribe()
        return Response(events.stream(q), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache",
                                 "X-Accel-Buffering": "no"})

    gpu.ensure_started()
    return app


if __name__ == "__main__":
    application = create_app()
    try:
        application.run(host=config.HOST, port=config.PORT, threaded=True,
                        debug=False, use_reloader=False)
    except OSError as e:
        print(f"端口 {config.PORT} 已被占用（可能是同一个服务在跑）：{e}")
        raise SystemExit(0)
