"""清空 ComfyUI 队列：跑重活之前先 interrupt + clear。"""
import json
import urllib.request

BASE = 'http://127.0.0.1:7187'


def post(path, payload):
    req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(),
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.status


print('interrupt', post('/interrupt', {}))
print('clear    ', post('/queue', {'clear': True}))
