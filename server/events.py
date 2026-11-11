"""进程内事件总线：写库 + 广播给 SSE 订阅者。页面永不依赖 agent 才能更新。"""
import itertools
import json
import queue
import threading
import time

from config import SSE_QUEUE_CAP
from store import db

_seq = itertools.count(1)
_subs = set()
_lock = threading.Lock()


def publish(kind, payload=None, task_id=""):
    ev = {
        "seq": next(_seq),
        "ts": time.time(),
        "task_id": task_id,
        "kind": kind,
        "payload": payload or {},
    }
    try:
        with db() as conn:
            conn.execute(
                "INSERT INTO events (ts, task_id, kind, payload) VALUES (?,?,?,?)",
                (ev["ts"], task_id, kind, json.dumps(payload or {}, ensure_ascii=False)),
            )
    except Exception:
        pass
    with _lock:
        targets = list(_subs)
    for q in targets:
        if q.qsize() >= SSE_QUEUE_CAP:
            continue
        q.put(ev)
    return ev


def subscribe():
    q = queue.Queue()
    with _lock:
        _subs.add(q)
    return q


def unsubscribe(q):
    with _lock:
        _subs.discard(q)


def stream(q, heartbeat=15.0):
    """SSE 生成器；心跳保证前端能区分“没消息”和“断了”。"""
    try:
        while True:
            try:
                ev = q.get(timeout=heartbeat)
            except queue.Empty:
                yield ": ping\n\n"
                continue
            yield "event: ev\ndata: %s\n\n" % json.dumps(ev, ensure_ascii=False)
    finally:
        unsubscribe(q)
