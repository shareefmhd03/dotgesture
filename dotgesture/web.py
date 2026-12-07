"""Local web server for the DotGesture window: static UI, a small JSON API and the camera stream.

Listens on 127.0.0.1 only. Every API call and the stream must carry the random token made at
start-up (it is put in the window's URL), so web pages open in a normal browser can't send
DotGesture commands.
"""
import json
import mimetypes
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import cv2

from . import actions
from .config import (ACTION_TYPES, BUILTIN_GESTURES, DEFAULT_CONFIG, GESTURE_HELP, SWIPES)

UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")
MAX_BODY = 1 << 20      # 1 MB: far more than any real request


def _coerce(key, value):
    """A setting from the page, converted to the type of its default (ValueError if it can't be)."""
    import math
    d = DEFAULT_CONFIG["settings"][key]
    if isinstance(d, bool):
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        return value
    if isinstance(d, (int, float)):
        if isinstance(value, bool):
            raise ValueError(f"{key} must be a number")
        v = float(value)
        if not math.isfinite(v):
            raise ValueError(f"{key} must be a number")
        return int(round(v)) if isinstance(d, int) else v
    if isinstance(d, list):
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise ValueError(f"{key} must be a list of names")
        return value
    return str(value)

GESTURE_NAMES = {
    "point": "Point", "L": "L-shape", "pinch": "Pinch", "pinch_middle": "Middle pinch",
    "ok": "OK sign", "peace": "Peace", "three": "Three fingers", "four": "Four fingers",
    "open_palm": "Open hand", "fist": "Fist", "thumbs_up": "Thumbs up", "thumbs_down": "Thumbs down",
    "rock": "Rock", "call": "Shaka", "love": "I love you", "pinky": "Pinky up",
    "swipe_left": "Swipe left", "swipe_right": "Swipe right", "swipe_up": "Swipe up", "swipe_down": "Swipe down",
    "swipe2_left": "Two-finger swipe left", "swipe2_right": "Two-finger swipe right",
}

_apps_cache = None
_apps_lock = threading.Lock()


def start_apps():
    """Every app in the Start menu, Store apps included: [{name, target}].
    'shell:AppsFolder\\<AppID>' opens desktop programs and Store apps alike."""
    global _apps_cache
    with _apps_lock:
        if _apps_cache is None:
            import subprocess
            try:
                out = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                    capture_output=True, timeout=20, creationflags=0x08000000)
                data = json.loads(out.stdout.decode("utf-8") or "[]")
                if isinstance(data, dict):
                    data = [data]
            except Exception:
                data = []
            seen, apps = set(), []
            for a in data:
                name, aid = (a.get("Name") or "").strip(), a.get("AppID")
                if not name or not aid or name.lower().startswith("uninstall") or name.lower() in seen:
                    continue
                seen.add(name.lower())
                apps.append({"name": name, "target": "shell:AppsFolder\\" + aid})
            _apps_cache = sorted(apps, key=lambda x: x["name"].lower())
        return _apps_cache


class _OwnPort(ThreadingHTTPServer):
    """An HTTP server that owns its port. Python's default lets another program on
    Windows bind the same port too (SO_REUSEADDR) and take over some of the window's
    requests; exclusive use stops that."""
    allow_reuse_address = False

    def server_bind(self):
        import socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Server:
    def __init__(self, cfg, engine, on_quit=None):
        self.cfg, self.engine, self.on_quit = cfg, engine, on_quit
        self.token = secrets.token_urlsafe(24)
        self.viewers = 0
        self.viewers_lock = threading.Lock()
        self.last_poll = 0.0
        handler = self._handler()
        for port in (4790, 4791, 4792, 0):
            try:
                self.httpd = _OwnPort(("127.0.0.1", port), handler)
                break
            except OSError:
                continue
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/?t={self.token}"

    def stop(self):
        self.httpd.shutdown()

    # ---- API -------------------------------------------------------------------------
    def meta(self):
        return {
            "builtin": BUILTIN_GESTURES, "swipes": SWIPES, "names": GESTURE_NAMES, "help": GESTURE_HELP,
            "actions": ACTION_TYPES, "hotkeys": actions.HOTKEY_PRESETS, "mouse": actions.MOUSE_PRESETS,
            "defaults": DEFAULT_CONFIG["settings"],
        }

    def state(self, with_logs=False):
        e, cfg = self.engine, self.cfg
        st = e.status
        rec = None
        if e.recording:
            now = time.perf_counter()
            r = e.recording
            rec = {"name": r["name"], "phase": "ready" if now < r["start"] else "rec",
                   "left": max(0.0, (r["start"] if now < r["start"] else r["end"]) - now)}
        out = {
            "running": e.running, "paused": e.paused, "error": e.error,
            "gesture": st["gesture"], "hand": st["hand"], "app": st["app"],
            "fps": round(st["fps"], 1), "latency": round(st.get("latency_ms", 0)),
            "recording": rec, "result": e.record_result, "log_count": e.log_count,
            "settings": cfg.settings, "profiles": cfg.data["profiles"],
            "custom": {k: len(v) for k, v in cfg.custom.items()}, "version": cfg.version,
            "face": {"available": e.face.available, "enrolled": e.face.enrolled, "people": e.face.names,
                     "teaching": max(0.0, e.face.teach["end"] - time.perf_counter()) if e.face.teach else None,
                     "result": e.face.result, "locked": bool(st.get("locked")), "seen": bool(st.get("face"))},
        }
        if with_logs:
            out["logs"] = list(e.logs)[::-1]
        return out

    def post(self, path, body):
        cfg, e = self.cfg, self.engine
        if path == "/api/settings":
            with cfg.lock:
                # converted first, so a bad value can't half-apply or break the camera loop
                vals = {k: _coerce(k, v) for k, v in (body.get("values") or {}).items()
                        if k in DEFAULT_CONFIG["settings"]}
                cfg.settings.update(vals)
            cfg.save()
        elif path == "/api/settings/reset":
            with cfg.lock:
                cfg.data["settings"] = dict(DEFAULT_CONFIG["settings"])
            cfg.save()
        elif path == "/api/mapping/save":
            prof, idx, m = body["profile"], body.get("index"), body["mapping"]
            if m.get("action") not in ACTION_TYPES or m.get("gesture") not in cfg.all_gestures():
                return {"ok": False, "error": "Unknown gesture or action"}
            with cfg.lock:
                lst = cfg.data["profiles"].setdefault(prof, [])
                dup = [k for k, x in enumerate(lst) if x["gesture"] == m["gesture"] and k != idx]
                if idx is None or idx >= len(lst):
                    lst.append(m)
                else:
                    lst[idx] = m
                lst[:] = [x for k, x in enumerate(lst) if k not in dup]
            cfg.save()
        elif path == "/api/mapping/delete":
            with cfg.lock:
                lst = cfg.data["profiles"].get(body["profile"], [])
                if 0 <= body["index"] < len(lst):
                    del lst[body["index"]]
            cfg.save()
        elif path == "/api/profile/add":
            name = (body.get("name") or "").strip().lower()
            if not name:
                return {"ok": False, "error": "Type the program's name"}
            if not name.endswith(".exe"):
                name += ".exe"
            with cfg.lock:
                cfg.data["profiles"].setdefault(name, [])
            cfg.save()
            return {"ok": True, "name": name}
        elif path == "/api/profile/delete":
            if body.get("name") != "default":
                with cfg.lock:
                    cfg.data["profiles"].pop(body.get("name"), None)
                cfg.save()
        elif path == "/api/camera":
            if body.get("on") and not e.running:
                e.start()
            elif not body.get("on") and e.running:
                threading.Thread(target=e.stop, daemon=True).start()
        elif path == "/api/pause":
            want = body.get("paused")
            if want is None or bool(want) != e.paused:
                e.toggle_pause()
        elif path == "/api/teach":
            name = (body.get("name") or "").strip().lower().replace(" ", "_")
            if not name:
                return {"ok": False, "error": "Give it a name first"}
            if name in BUILTIN_GESTURES or name in SWIPES:
                return {"ok": False, "error": "That's a built-in gesture name. Pick another."}
            if not e.running:
                e.start()
            e.record(name)
            return {"ok": True, "name": name}
        elif path == "/api/face/teach":
            if not e.face.available:
                return {"ok": False, "error": "The face models are missing from this install."}
            if not e.running:
                e.start()
            name = " ".join(str(body.get("name") or "").split())[:30] or "Me"
            e.face.start_teach(time.perf_counter(), name)
        elif path == "/api/face/forget":
            e.face.forget(body.get("name"))
            if not e.face.enrolled:
                cfg.settings["face_lock"] = False
                cfg.save()
        elif path == "/api/custom/delete":
            n = body.get("name")
            with cfg.lock:
                cfg.custom.pop(n, None)
                for p in cfg.data["profiles"].values():
                    p[:] = [m for m in p if m["gesture"] != n]
            cfg.save()
        elif path == "/api/try":
            m = body["mapping"]
            d = actions.Dispatcher(cfg, e.log, lambda: None)
            e.log("Trying the action in 2 s — switch to the window you want it in")
            threading.Timer(2.0, lambda: d.run_once(m)).start()
        elif path == "/api/quit":
            if self.on_quit:
                threading.Timer(0.2, self.on_quit).start()
        else:
            return None
        return {"ok": True}

    # ---- HTTP plumbing -----------------------------------------------------------------
    def _handler(self):
        srv = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _authed(self, q):
                given = self.headers.get("X-Token") or (q.get("t") or [""])[0]
                return secrets.compare_digest(given.encode("utf-8", "replace"), srv.token.encode())

            def _local_host(self):
                # Only this PC's own address: a web page can't reach the server through a
                # look-alike domain name pointed at 127.0.0.1 (DNS rebinding).
                host = (self.headers.get("Host") or "").lower()
                return host in (f"127.0.0.1:{srv.port}", f"localhost:{srv.port}")

            def _send(self, code, body, ctype="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self._privacy_headers()
                self.end_headers()
                self.wfile.write(data)

            def _privacy_headers(self):
                # The window may only talk to this app on this PC: no outside scripts,
                # images, fonts or requests can load, nothing can be sent elsewhere, other
                # sites can't frame it, and the token in the address never goes out as a referrer.
                self.send_header("Content-Security-Policy",
                                 "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                                 "img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; "
                                 "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")

            def do_GET(self):
                if not self._local_host():
                    return self._send(403, b"forbidden", "text/plain")
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if u.path.startswith("/api/") or u.path == "/stream":
                    if not self._authed(q):
                        return self._send(403, {"ok": False, "error": "forbidden"})
                    if u.path == "/api/state":
                        srv.last_poll = time.time()
                        return self._send(200, srv.state(with_logs="logs" in q))
                    if u.path == "/api/meta":
                        return self._send(200, srv.meta())
                    if u.path == "/api/apps":
                        return self._send(200, start_apps())
                    if u.path == "/stream":
                        return self._stream()
                    return self._send(404, {"ok": False})
                name = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
                p = os.path.normpath(os.path.join(UI_DIR, name))
                try:
                    inside = os.path.commonpath([os.path.normcase(p), os.path.normcase(UI_DIR)])                         == os.path.normcase(UI_DIR)
                except ValueError:      # another drive
                    inside = False
                if not inside or not os.path.isfile(p):
                    return self._send(404, b"not found", "text/plain")
                with open(p, "rb") as f:
                    self._send(200, f.read(), (mimetypes.guess_type(p)[0] or "application/octet-stream")
                               + ("; charset=utf-8" if p.endswith((".html", ".js", ".css")) else ""))

            def do_POST(self):
                u = urlparse(self.path)
                if not self._local_host() or not self._authed(parse_qs(u.query)):
                    return self._send(403, {"ok": False, "error": "forbidden"})
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if not 0 <= n <= MAX_BODY:
                        return self._send(413, {"ok": False, "error": "too large"})
                    body = json.loads(self.rfile.read(n) or b"{}")
                    res = srv.post(u.path, body)
                except Exception as ex:
                    return self._send(400, {"ok": False, "error": str(ex)})
                if res is None:
                    return self._send(404, {"ok": False})
                self._send(200, res)

            def _stream(self):
                """MJPEG: the camera picture (with the hand skeleton) at up to ~20 fps."""
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self._privacy_headers()
                self.end_headers()
                with srv.viewers_lock:
                    srv.viewers += 1
                srv.engine.want_preview = True
                last = None
                try:
                    while True:
                        f = srv.engine.get_frame()
                        if f is not None and f is not last:
                            last = f
                            ok, jpg = cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 72])
                            if ok:
                                b = jpg.tobytes()
                                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                                 + str(len(b)).encode() + b"\r\n\r\n" + b + b"\r\n")
                                self.wfile.flush()
                        time.sleep(0.05)
                except (ConnectionError, OSError):
                    pass
                finally:
                    with srv.viewers_lock:
                        srv.viewers -= 1
                        if srv.viewers <= 0:
                            srv.engine.want_preview = False

        return H
