"""WD14 语义闸门：直接 import skill 里的 wd14_gate（不复制实现，只复用）。"""
import sys
import threading
from pathlib import Path

SKILL_SCRIPTS = Path(r"C:\Users\Administrator\.dsh\skills\comfyui-image-generation\scripts")
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

_lock = threading.Lock()
_tagger = None


def _get():
    global _tagger
    with _lock:
        if _tagger is None:
            try:
                import wd14_gate
                _tagger = wd14_gate.Tagger()
            except BaseException as e:
                raise RuntimeError(f"WD14 不可用：{type(e).__name__}: {e}")
        return _tagger


def classify(path, threshold=0.35):
    import wd14_gate
    rating, tags = _get().run(str(path), threshold)
    verdict = wd14_gate.verdict(rating, tags)
    tagset = set(tags)
    return {
        "verdict": verdict,
        "rating": rating,
        "threshold": threshold,
        "tags": tags,
        "block_tags": sorted(wd14_gate.BLOCK_TAGS & tagset),
        "watch_tags": sorted(wd14_gate.WATCH_TAGS & tagset),
        "escalated": bool(wd14_gate.overkill(rating, tags)),
        "pose_level": bool(wd14_gate.pose_level(tags)),
    }
