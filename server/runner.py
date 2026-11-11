"""任务队列 worker：一次只向 ComfyUI 提交 1 个，串行执行。

完成判定用 /history 轮询（可靠），进度用 WS（实时）。任何失败都落成可读错误，不会静默消失。
"""
import json
import re
import threading
import time
import traceback

import comfy_client
import config
import events
import gate
import graphs
import staging
import store
from graph_validate import strip, validate

_REF = re.compile(r"^@([PMCD]\d{2,}|J\d{2,}(?:\.out\d+)?)$", re.I)


class Cancelled(Exception):
    pass


def deps_from_spec(spec):
    deps = set()
    for value in (spec or {}).values():
        if isinstance(value, str):
            m = _REF.match(value.strip())
            if m and m.group(1).upper().startswith("J"):
                deps.add(m.group(1).split(".")[0].upper())
    return sorted(deps)


def resolve_source(task_id, value):
    """@P0001 → 资产路径；@J0003.out0 → 该任务项第 0 个输出；绝对路径原样。"""
    if not isinstance(value, str):
        return value
    text = value.strip()
    m = _REF.match(text)
    if not m:
        return text
    token = m.group(1)
    if token.upper()[0] in ("P", "M", "D", "C"):
        art = store.find_artifact(task_id, token.upper())
        if not art:
            raise RuntimeError(f"引用不存在：{token}")
        return str(store.artifact_abs_path(art))
    job_part, _, out_part = token.partition(".")
    out_index = int(out_part.replace("out", "")) if out_part else 0
    art = store.find_artifact_by_job(task_id, job_part.upper(), out_index)
    if not art:
        raise RuntimeError(f"引用不存在：{token}（上游任务项还没产出）")
    return str(store.artifact_abs_path(art))


class Runner(threading.Thread):
    daemon = True

    def __init__(self):
        super().__init__(name="job-runner")
        self.client_id = comfy_client.new_client_id()
        self.progress = comfy_client.ProgressState()
        self.ws = comfy_client.ProgressWS(self.client_id, self.progress)
        self.stop_flag = threading.Event()
        self.cancel_requests = set()
        self.current = None

    def run(self):
        self.ws.start()
        while not self.stop_flag.is_set():
            job = None
            try:
                job = store.claim_next_job()
                if not job:
                    self.stop_flag.wait(1.0)
                    continue
                self.current = job["uid"]
                self._run_job(job)
            except Exception:
                traceback.print_exc()
                self.stop_flag.wait(1.5)
            finally:
                self.current = None

    # ------------------------------------------------------------------
    def cancel(self, uid):
        self.cancel_requests.add(uid)
        if self.current == uid:
            comfy_client.interrupt()

    def _run_job(self, job):
        uid, task_id, jid = job["uid"], job["task_id"], job["id"]
        t_begin = time.time()
        store.update_job(uid, status="running", started_at=t_begin, progress=0.0)
        events.publish("job.started", {"uid": uid, "id": jid, "title": job["title"]}, task_id)
        prompt_id = ""
        try:
            spec = json.loads(job["spec"] or "{}")
            template = spec.get("template")
            if not template:
                raise RuntimeError("spec 缺 template")
            # 先解析源图：模板需要按源图比例补尺寸（upscale 只给 width 时算 height）
            sources = {}
            for slot in ("init", "control", "mask"):
                value = spec.get(f"{slot}_image")
                if value:
                    sources[slot] = resolve_source(task_id, value)
            source_sizes = {}
            for slot, path in sources.items():
                try:
                    from PIL import Image as _Image
                    with _Image.open(path) as _im:
                        source_sizes[slot] = _im.size
                except Exception:
                    pass
            # 蒙版体检：repaint 只吃红通道，空蒙版会静默不重绘 → 派发前归一或直接失败
            mask_info = None
            if sources.get("mask"):
                import masks
                sources["mask"], mask_info = masks.normalize_for_repaint(sources["mask"], jid)
            graph, meta = graphs.build(template, spec, source_sizes)
            meta["source_sizes"] = {k: list(v) for k, v in source_sizes.items()}
            if mask_info:
                meta["mask_check"] = mask_info
            staging_records = staging.stage(graph, jid, sources)

            clean = strip(graph)
            ok, errors = validate(clean)
            if not ok:
                raise RuntimeError("图校验未通过 → " + "；".join(errors[:6]))

            self._save_graph(task_id, jid, clean, meta)
            store.update_job(uid, spec=json.dumps(
                {**spec, "_staged": staging_records, "_meta": meta}, ensure_ascii=False))

            prompt_id = comfy_client.submit(clean, self.client_id)
            t_submit = time.time()
            store.update_job(uid, comfy_prompt_id=prompt_id)

            deadline = time.time() + float(spec.get("timeout_s", 1800))
            entry = None
            while True:
                if uid in self.cancel_requests:
                    comfy_client.interrupt()
                    raise Cancelled()
                if time.time() > deadline:
                    comfy_client.interrupt()
                    raise RuntimeError(f"超时（{int(deadline - time.time())}s 后仍未完成）")
                h = comfy_client.history(prompt_id)
                state = (h.get("status") or {}).get("status_str")
                if state == "error":
                    raise RuntimeError("ComfyUI 执行出错：" + json.dumps(
                        (h.get("status") or {}).get("messages", [])[-2:], ensure_ascii=False)[:800])
                entry = h.get(prompt_id)
                if entry and entry.get("outputs"):
                    break
                p = self.progress.get(prompt_id)
                frac = 0.0
                if p.get("max"):
                    frac = float(p.get("value", 0)) / float(p["max"])
                store.update_job(uid, progress=round(frac, 4))
                events.publish("job.progress", {"uid": uid, "progress": round(frac, 4),
                                                "node": p.get("node")}, task_id)
                time.sleep(0.7)

            meta = dict(meta or {})
            extra_inputs = []
            for ref in (spec.get('inputs') or []):
                art = self._artifact_from_ref(task_id, ref)
                if art and art['uid'] not in extra_inputs:
                    extra_inputs.append(art['uid'])
            meta['inputs'] = list(dict.fromkeys(self._inputs(task_id, spec) + extra_inputs))
            t_sample = time.time()
            artifacts = self._collect(task_id, uid, jid, entry, meta,
                                      self._parent_uid(task_id, spec))
            t_done = time.time()
            try:
                import json as _json
                import os as _os
                row = {
                    "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "task": task_id, "id": jid,
                    "template": spec.get("template"), "base": spec.get("base"),
                    "steps": spec.get("steps"), "w": spec.get("width"), "h": spec.get("height"),
                    "prepare": round(t_submit - t_begin, 2),
                    "sample": round(t_sample - t_submit, 2),
                    "collect": round(t_done - t_sample, 2),
                    "total": round(t_done - t_begin, 2),
                }
                logp = _os.path.join(str(config.RUNTIME_DIR), "jobs.jsonl")
                _os.makedirs(_os.path.dirname(logp), exist_ok=True)
                with open(logp, "a", encoding="utf-8") as fh:
                    fh.write(_json.dumps(row, ensure_ascii=False) + "\n")
            except Exception:
                pass
            store.update_job(uid, status="done", progress=1.0, finished_at=time.time())
            events.publish("job.done", {"uid": uid, "id": jid,
                                        "artifacts": [a["id"] for a in artifacts]}, task_id)
        except Cancelled:
            store.update_job(uid, status="cancelled", finished_at=time.time())
            events.publish("job.cancelled", {"uid": uid, "id": jid}, task_id)
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"[:1500]
            store.update_job(uid, status="failed", error=msg, finished_at=time.time())
            events.publish("job.failed", {"uid": uid, "id": jid, "error": msg}, task_id)
        finally:
            self.cancel_requests.discard(uid)
            self.progress.clear(prompt_id) if prompt_id else None
            staging.cleanup(jid)
            try:
                import masks
                masks.cleanup(jid)
            except Exception:
                pass

    # ------------------------------------------------------------------
    def _save_graph(self, task_id, jid, graph, meta):
        task = store.get_task(task_id)
        wf_dir = store.task_root(task) / "wf"
        wf_dir.mkdir(parents=True, exist_ok=True)
        name = f"{jid}_{meta.get('template', 'graph')}.json"
        (wf_dir / name).write_text(
            json.dumps({"graph": graph, "meta": meta}, ensure_ascii=False, indent=1),
            encoding="utf-8")
        store.update_job(f"{task_id}:{jid}", graph_rel_path=f"wf/{name}")

    def _artifact_from_ref(self, task_id, ref):
        """@P01 / @J05.out0 / 绝对路径 → 资产行。绝对路径按**文件名**匹配，避开分隔符差异。"""
        if not isinstance(ref, str) or not ref.strip():
            return None
        text = ref.strip()
        if text.startswith("@"):
            try:
                return store.find_artifact(task_id, text[1:].upper())
            except Exception:
                return None
        from pathlib import Path
        name = Path(text).name.lower()
        if not name:
            return None
        for a in store.list_artifacts(task_id):
            try:
                if Path(str(a["rel_path"])).name.lower() == name:
                    return a
            except Exception:
                continue
        return None

    def _inputs(self, task_id, spec):
        out = []
        for key in ("init_image", "control_image", "mask_image"):
            art = self._artifact_from_ref(task_id, spec.get(key))
            if art and art["uid"] not in out:
                out.append(art["uid"])
        return out

    def _parent_uid(self, task_id, spec):
        for key in ("init_image", "image", "init"):
            art = self._artifact_from_ref(task_id, spec.get(key))
            if art:
                return art["uid"]
        return None
    def _collect(self, task_id, uid, jid, entry, meta, parent_uid=None):
        made = []
        for node_id, out in (entry.get("outputs") or {}).items():
            for i, img in enumerate(out.get("images") or []):
                data = comfy_client.view(img.get("filename", ""), img.get("subfolder", ""),
                                         img.get("type", "temp"))
                art = store.add_artifact(
                    task_id, data, f"{jid}_n{node_id}_o{i}.png", origin="gen", prefix="P",
                    label=f"{jid} out{i}", parent_uid=parent_uid,
                    meta={"job_uid": uid, "out_index": i, "node": node_id,
                          "comfy_file": img.get("filename", ""),
                          "template": meta.get("template"), "seed": meta.get("seed"),
                          "base": meta.get("base"), "loras": meta.get("loras"),
                          "inputs": meta.get("inputs") or []})
                try:
                    g = gate.classify(store.artifact_abs_path(art))
                    art = store.set_gate(art["uid"], verdict=g["verdict"], tags=g["tags"],
                                         threshold=g["threshold"],
                                         note=f"rating={g['rating']}")
                except Exception as e:
                    art = store.set_gate(art["uid"], verdict="pending",
                                         note=f"gate 失败：{type(e).__name__}: {e}")
                made.append(art)
                events.publish("artifact.added", {"artifact": art}, task_id)
        if not made:
            raise RuntimeError("ComfyUI 跑完了但没有输出图片")
        return made
