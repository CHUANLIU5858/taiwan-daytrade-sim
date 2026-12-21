#!/usr/bin/env python3
"""台股當沖模擬公開頁部署（Cloudflare Workers + KV）。

流程：確保 KV namespace → 產生/讀取本機 push token（~/.config/daytrade-sim/push.json，
0600，不進 repo）→ PUT Worker（綁定 KV + secret_text PUSH_TOKEN）→ 啟用 workers.dev
子網域 → 驗證 /、/api/state、/health 與未授權推送被拒。
用法：python3 scripts/deploy.py
"""
import json, os, secrets, sys, time, urllib.request, urllib.error

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request

ACC = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
if not ACC:
    print("請先設定環境變數 CLOUDFLARE_ACCOUNT_ID（Cloudflare 帳號 ID，不寫入 repo）")
    sys.exit(1)
SCRIPT = "taiwan-daytrade-sim"
KV_TITLE = "taiwan-daytrade-sim-state"
ROOT = os.path.expanduser("~/workspace/goals/spark-api/public-app")
CFG_DIR = os.path.expanduser("~/.config/daytrade-sim")
CFG_PATH = os.path.join(CFG_DIR, "push.json")
SITE = "https://taiwan-daytrade-sim.quanliu-nutrition.workers.dev"


def req(method, path, body=None, raw=None, ctype=None):
    url = "https://api.cloudflare.com/client/v4" + path
    data = raw
    headers = {}
    if body is not None:
        data = json.dumps(body).encode(); headers["Content-Type"] = "application/json"
    elif ctype:
        headers["Content-Type"] = ctype
    r = urllib.request.Request(url, data=data, method=method, headers=headers)
    add_surrogate_to_request(r, "custom.cloudflare-api", allowed_hosts=["api.cloudflare.com"])
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            txt = resp.read().decode()
            return json.loads(txt) if txt.strip() else {}
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            j = json.loads(txt)
        except Exception:
            j = {"raw": txt[:2000]}
        return {"_http_status": e.code, **(j if isinstance(j, dict) else {"result": j})}


def ensure_kv():
    lst = req("GET", f"/accounts/{ACC}/storage/kv/namespaces?per_page=100")
    for ns in lst.get("result", []):
        if ns.get("title") == KV_TITLE:
            print("kv exists:", ns["id"]); return ns["id"]
    created = req("POST", f"/accounts/{ACC}/storage/kv/namespaces", {"title": KV_TITLE})
    if not created.get("success"):
        print("KV CREATE FAIL", created); sys.exit(1)
    print("kv created:", created["result"]["id"])
    return created["result"]["id"]


def ensure_token():
    os.makedirs(CFG_DIR, exist_ok=True)
    if os.path.exists(CFG_PATH):
        with open(CFG_PATH) as f:
            cfg = json.load(f)
        if cfg.get("token"):
            cfg["url"] = SITE
            return cfg["token"]
    token = secrets.token_hex(32)
    with open(CFG_PATH, "w") as f:
        json.dump({"url": SITE, "token": token}, f)
    os.chmod(CFG_PATH, 0o600)
    print("push token generated ->", CFG_PATH)
    return token


def put_worker(kv_id, token):
    with open(os.path.join(ROOT, "worker.js"), "rb") as f:
        script = f.read()
    metadata = {
        "main_module": "worker.js",
        "compatibility_date": "2025-11-01",
        "bindings": [
            {"type": "kv_namespace", "name": "SIM", "namespace_id": kv_id},
            {"type": "secret_text", "name": "PUSH_TOKEN", "text": token},
        ],
    }
    boundary = "----cfdeploy" + secrets.token_hex(8)
    parts = b""
    parts += f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\nContent-Type: application/json\r\n\r\n".encode()
    parts += json.dumps(metadata).encode() + b"\r\n"
    parts += f"--{boundary}\r\nContent-Disposition: form-data; name=\"worker.js\"; filename=\"worker.js\"\r\nContent-Type: application/javascript+module\r\n\r\n".encode()
    parts += script + b"\r\n"
    parts += f"--{boundary}--\r\n".encode()
    res = req("PUT", f"/accounts/{ACC}/workers/scripts/{SCRIPT}", raw=parts,
              ctype=f"multipart/form-data; boundary={boundary}")
    if not res.get("success"):
        print("PUT WORKER FAIL", res); sys.exit(1)
    print("worker deployed, id:", res["result"].get("id"))


def enable_subdomain():
    res = req("POST", f"/accounts/{ACC}/workers/scripts/{SCRIPT}/subdomain", {"enabled": True})
    print("subdomain:", res.get("success"), res.get("result"))


def fetch(path, method="GET", headers=None, data=None):
    # 用 curl 驗證（本機 urllib 對 workers.dev 連線不穩；curl 實測正常）
    import subprocess
    cmd = ["curl", "-s", "-w", "\n%{http_code}",
           "-A", "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
           "-X", method]
    for k, v in (headers or {}).items():
        cmd += ["-H", f"{k}: {v}"]
    if data is not None:
        cmd += ["--data-binary", data.decode() if isinstance(data, bytes) else data]
    cmd.append(SITE + path)
    for _ in range(3):
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
        body, _, code = out.rpartition("\n")
        if code.strip().isdigit() and int(code) != 0:
            return int(code), body
        time.sleep(3)
    return 0, ""


def verify(token):
    ok = True
    for attempt in range(6):
        code, _ = fetch("/health")
        if code == 200:
            break
        time.sleep(5)
    print("GET /health ->", code); ok &= code == 200
    code, body = fetch("/")
    print("GET / ->", code, "has title:", "台股當沖模擬" in body); ok &= code == 200 and "台股當沖模擬" in body
    code, body = fetch("/api/state")
    print("GET /api/state ->", code); ok &= code == 200
    code, _ = fetch("/api/push", method="POST", data=b"{}", headers={"Content-Type": "application/json"})
    print("POST /api/push (no token) ->", code); ok &= code == 401
    print("VERIFY", "PASS" if ok else "FAIL")
    return ok


if __name__ == "__main__":
    kv_id = ensure_kv()
    token = ensure_token()
    put_worker(kv_id, token)
    enable_subdomain()
    if not verify(token):
        sys.exit(1)
    print("SITE:", SITE)
