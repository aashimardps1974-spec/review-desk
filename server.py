"""Review Desk, OpenAI edition.

A tiny local server (Python standard library only, nothing to install).
It serves the app from ./public and forwards three kinds of calls to OpenAI,
so your API key stays on your computer and never reaches the browser:

  POST /api/chat  -> review points, Ask Desk answers (OpenAI vision model)
  POST /api/edit  -> the new image, made by OpenAI's image edit model

Run:  python server.py     then open http://127.0.0.1:8000
"""
import base64
import hmac
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"


def load_env():
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()
KEY = os.environ.get("OPENAI_API_KEY", "").strip().strip('"').strip("'").strip()
if KEY.startswith("OPENAI_API_KEY="):
    KEY = KEY.split("=", 1)[1].strip()
TEXT_MODEL = os.environ.get("OPENAI_TEXT_MODEL", "gpt-4.1")
IMAGE_MODEL = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-2")
IMAGE_QUALITY = os.environ.get("OPENAI_IMAGE_QUALITY", "medium")  # low | medium | high
IMAGE_MODE = os.environ.get("OPENAI_IMAGE_MODE", "auto").strip().lower()  # auto | edit | generate
PORT = int(os.environ.get("PORT", "8000"))
# Render (and most hosts) need 0.0.0.0. Render sets RENDER=true, so no HOST setting is needed there.
HOST = "0.0.0.0" if os.environ.get("RENDER") else os.environ.get("HOST", "127.0.0.1")
APP_PASSWORD = os.environ.get("APP_PASSWORD", "").strip()  # protects your OpenAI credit when the site is public
MAX_IMAGES_PER_HOUR = int(os.environ.get("MAX_IMAGES_PER_HOUR", "30"))
API = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")


class ApiError(Exception):
    def __init__(self, message, code="openai_error", status=502):
        super().__init__(message)
        self.code, self.status = code, status


def openai_call(req, timeout):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(body)["error"]["message"]
        except Exception:
            msg = body[:300]
        raise ApiError(msg, "openai_%d" % e.code, 502)
    except urllib.error.URLError as e:
        raise ApiError("Cannot reach OpenAI: %s" % e.reason, "network", 502)


def need_key():
    if not KEY:
        raise ApiError("OPENAI_API_KEY is missing. Put it in the .env file and restart.", "no_key", 500)


def chat(data):
    need_key()
    msgs = [{"role": m.get("role", "user"), "content": str(m.get("content", ""))} for m in data.get("messages", [])]
    images = [i for i in data.get("images", []) if isinstance(i, str) and i.startswith("data:image/")]
    if images and msgs:
        for i in range(len(msgs) - 1, -1, -1):
            if msgs[i]["role"] == "user":
                parts = [{"type": "text", "text": msgs[i]["content"]}]
                parts += [{"type": "image_url", "image_url": {"url": u}} for u in images]
                msgs[i]["content"] = parts
                break
    body = {"model": TEXT_MODEL, "messages": msgs}
    if data.get("json"):
        body["response_format"] = {"type": "json_object"}
    req = urllib.request.Request(
        API + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"},
    )
    out = openai_call(req, 180)
    return {"text": out["choices"][0]["message"]["content"] or ""}


def multipart(fields, files):
    boundary = "----rd" + uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (boundary, k, v)).encode("utf-8"))
    for k, (name, ctype, content) in files.items():
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\nContent-Type: %s\r\n\r\n' % (boundary, k, name, ctype)).encode("utf-8"))
        parts.append(content)
        parts.append(b"\r\n")
    parts.append(("--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


def edit_image(data):
    need_key()
    url = data.get("image", "")
    if not url.startswith("data:image/") or "," not in url:
        raise ApiError("No image received.", "bad_request", 400)
    head, b64 = url.split(",", 1)
    ctype = head[5:].split(";")[0] or "image/png"
    ext = "jpg" if "jpeg" in ctype else "png"
    raw = base64.b64decode(b64)
    size = data.get("size") if data.get("size") in ("1024x1024", "1536x1024", "1024x1536") else "auto"
    fields = {"model": IMAGE_MODEL, "prompt": str(data.get("prompt", ""))[:30000], "size": size, "quality": IMAGE_QUALITY, "n": "1"}
    last = None
    for with_fidelity in (True, False):
        f = dict(fields)
        if with_fidelity:
            f["input_fidelity"] = "high"  # keep the original design as intact as possible
        body, ct = multipart(f, {"image": ("design." + ext, ctype, raw)})
        req = urllib.request.Request(API + "/images/edits", data=body, headers={"Authorization": "Bearer " + KEY, "Content-Type": ct})
        try:
            out = openai_call(req, 300)
            item = out["data"][0]
            if item.get("b64_json"):
                return {"image": "data:image/png;base64," + item["b64_json"], "model": IMAGE_MODEL}
            raise ApiError("OpenAI returned no image data.", "no_image")
        except ApiError as e:
            last = e
            if with_fidelity and "input_fidelity" in str(e).lower():
                continue
            raise
    raise last


def generate_image(data):
    """Uses POST /v1/images/generations (text to image).
    That endpoint cannot take your picture, so a vision model first writes a very detailed
    prompt that describes your design plus the requested changes, then the image is generated."""
    need_key()
    url = data.get("image", "")
    if not url.startswith("data:image/"):
        raise ApiError("No image received.", "bad_request", 400)
    brief = (
        "You write prompts for an image generator. Image 1 is an existing design. Write ONE very detailed prompt that makes the generator "
        "recreate this exact design with the requested changes applied. Describe: the format and aspect, the layout and where each element sits, "
        "every piece of text WORD FOR WORD in quotes with its size, weight, style and colour, the background, colours, shapes, photos and people "
        "(what they look like, pose, clothing), logos and emblems and where they are, and the overall style. Everything not covered by a change must "
        "stay the same. Output only the prompt.\n\nRequested changes and instructions:\n" + str(data.get("prompt", ""))[:6000]
    )
    desc = chat({"messages": [{"role": "user", "content": brief}], "images": [url]})["text"].strip()
    size = data.get("size") if data.get("size") in ("1024x1024", "1536x1024", "1024x1536") else "auto"
    body = {"model": IMAGE_MODEL, "prompt": desc[:30000], "size": size, "quality": IMAGE_QUALITY, "n": 1}
    req = urllib.request.Request(
        API + "/images/generations",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"},
    )
    out = openai_call(req, 300)
    item = out["data"][0]
    if item.get("b64_json"):
        return {"image": "data:image/png;base64," + item["b64_json"], "model": IMAGE_MODEL, "mode": "generate"}
    raise ApiError("OpenAI returned no image data.", "no_image")


def make_image(data):
    mode = IMAGE_MODE
    if mode == "generate":
        return generate_image(data)
    if mode == "edit":
        return edit_image(data)
    try:  # auto: edits keep your design best; fall back to generations if edits is refused
        return edit_image(data)
    except ApiError as e:
        if e.code in ("no_key", "bad_request", "network"):
            raise
        sys.stderr.write("edits failed (%s), using images/generations\n" % e)
        return generate_image(data)


JOBS = {}
RATE = {"t": 0.0, "n": 0}


def start_job(data):
    """Image jobs run in the background so slow image calls never hit a host's request timeout."""
    now = time.time()
    if now - RATE["t"] > 3600:
        RATE["t"], RATE["n"] = now, 0
    RATE["n"] += 1
    if RATE["n"] > MAX_IMAGES_PER_HOUR:
        raise ApiError("Hourly image limit reached. Try again later.", "rate_limited", 429)
    jid = uuid.uuid4().hex
    JOBS[jid] = {"status": "running", "t": now}

    def run():
        try:
            JOBS[jid] = {"status": "done", "result": make_image(data), "t": time.time()}
        except ApiError as e:
            sys.stderr.write("Job error: %s\n" % e)
            JOBS[jid] = {"status": "error", "error": str(e), "code": e.code, "t": time.time()}
        except Exception as e:  # noqa
            sys.stderr.write("Job crash: %r\n" % e)
            JOBS[jid] = {"status": "error", "error": "Server error: %s" % e, "code": "server_error", "t": time.time()}

    threading.Thread(target=run, daemon=True).start()
    for k in [k for k, v in list(JOBS.items()) if time.time() - v["t"] > 1800]:
        JOBS.pop(k, None)
    return {"job": jid}


HEALTH = {"t": 0.0, "v": None}


def health():
    """Safe to show publicly: only yes/no answers and a short reason, never the key."""
    if HEALTH["v"] and time.time() - HEALTH["t"] < 30:
        return HEALTH["v"]
    v = {"key_present": bool(KEY), "key_starts_with_sk": KEY.startswith("sk-"), "key_works": False,
         "image_model": IMAGE_MODEL, "image_model_available": False, "password_on": bool(APP_PASSWORD), "problem": ""}
    if not KEY:
        v["problem"] = "OPENAI_API_KEY is not set on the host."
    else:
        try:
            req = urllib.request.Request(API + "/models", headers={"Authorization": "Bearer " + KEY})
            ids = [m.get("id") for m in openai_call(req, 30).get("data", [])]
            v["key_works"] = True
            v["image_model_available"] = IMAGE_MODEL in ids
            if not v["image_model_available"]:
                v["problem"] = "The image model is not available. Set OPENAI_IMAGE_MODEL to gpt-image-2."
        except ApiError as e:
            v["problem"] = "OpenAI refused the key (%s)." % e.code if e.code != "network" else "Cannot reach OpenAI."
        except Exception:
            v["problem"] = "The key contains a character that cannot be sent. Paste it again."
    HEALTH["t"], HEALTH["v"] = time.time(), v
    return v


class Handler(BaseHTTPRequestHandler):
    server_version = "ReviewDesk/1.0"

    def authed(self):
        if not APP_PASSWORD:
            return True
        return hmac.compare_digest(self.headers.get("X-App-Password", ""), APP_PASSWORD)

    def log_message(self, fmt, *args):
        sys.stderr.write("%s\n" % (fmt % args))

    def send_json(self, status, obj):
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/job":
            if not self.authed():
                self.send_json(401, {"error": "Wrong or missing password.", "code": "auth"})
                return
            jid = self.path.split("id=", 1)[-1].split("&", 1)[0]
            self.send_json(200, JOBS.get(jid, {"status": "error", "error": "Job not found. Please try again.", "code": "no_job"}))
            return
        if path == "/api/health":
            self.send_json(200, health())
            return
        if path == "/api/config":
            self.send_json(200, {"password": bool(APP_PASSWORD)})
            return
        if path == "/":
            path = "/index.html"
        target = (PUBLIC / path.lstrip("/")).resolve()
        if path == "/index.html" and not target.is_file():  # page uploaded without its folder
            target = ROOT / "index.html"
        if (PUBLIC not in target.parents and target != ROOT / "index.html") or not target.is_file():
            self.send_error(404)
            return
        raw = target.read_bytes()
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".svg": "image/svg+xml"}.get(target.suffix, "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        try:
            if not self.authed():
                raise ApiError("Wrong or missing password.", "auth", 401)
            n = int(self.headers.get("Content-Length", "0"))
            if n > 40 * 1024 * 1024:
                raise ApiError("Request too large.", "too_large", 413)
            data = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/api/chat":
                self.send_json(200, chat(data))
            elif self.path == "/api/edit":
                self.send_json(200, start_job(data))
            else:
                self.send_error(404)
        except ApiError as e:
            sys.stderr.write("API error: %s\n" % e)
            self.send_json(e.status, {"error": str(e), "code": e.code})
        except Exception as e:  # noqa
            sys.stderr.write("Server error: %r\n" % e)
            self.send_json(500, {"error": "Server error: %s" % e, "code": "server_error"})


if __name__ == "__main__":
    if not KEY:
        print("WARNING: OPENAI_API_KEY is not set. Copy .env.example to .env and add your key.")
    print("Review Desk (OpenAI edition) on http://%s:%d   text=%s  image=%s  password=%s" % (HOST, PORT, TEXT_MODEL, IMAGE_MODEL, "on" if APP_PASSWORD else "off"), flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()

