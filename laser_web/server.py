"""Local web UI for a K40 laser (M2 Nano board). Run: python laser_web/server.py, then open http://127.0.0.1:8040"""
import ipaddress
import json
import os
import subprocess
import sys
import threading
import traceback
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from k40engine import Laser  # noqa: E402

# Localhost by default: this fires a laser. HOST=0.0.0.0 serves the LAN (e.g. on a Raspberry Pi).
HOST, PORT = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8040"))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
MAX_BODY = 200 * 1024 * 1024
laser = Laser()


def git(*args):
    try:
        return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True, timeout=300).stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"git {args[0]} failed: {getattr(e, 'stderr', '') or e}")


def update(_):
    """Fast-forward to GitHub's main, then exit so systemd restarts us on the new code."""
    if not os.environ.get("INVOCATION_ID"):  # set by systemd; without it nobody would restart us
        raise RuntimeError("Update only works on an install from pi/install.sh")
    if laser.busy():
        raise RuntimeError("A job is running")
    git("fetch", "origin", "main")
    if git("rev-parse", "HEAD") == git("rev-parse", "FETCH_HEAD"):
        return {"updated": False, "message": "Already up to date"}
    git("merge", "--ff-only", "FETCH_HEAD")
    subprocess.run([os.environ.get("UV", "uv"), "sync", "--frozen"], cwd=ROOT, check=True, timeout=600)
    threading.Timer(0.5, os._exit, (0,)).start()  # after the response is sent
    return {"updated": True, "message": "Updated to " + git("rev-parse", "--short", "HEAD") + ", restarting…"}


try:
    VERSION = git("rev-parse", "--short", "HEAD")
except RuntimeError:
    VERSION = None

ROUTES = {
    "/api/status": lambda b: None,
    "/api/connect": lambda b: laser.connect(),
    "/api/disconnect": lambda b: laser.disconnect(),
    "/api/home": lambda b: laser.home(),
    "/api/unlock": lambda b: laser.unlock(),
    "/api/stop": lambda b: laser.request_stop(),
    "/api/move": lambda b: laser.move_to(b["x"], b["y"]),
    "/api/bed": lambda b: laser.set_bed(b["width"], b["height"]),
    "/api/trace": lambda b: laser.trace(b["x"], b["y"], b["width"], b["height"], b.get("speed", 50)),
    "/api/job": lambda b: laser.run_job(b),
    "/api/update": update,
}


def same_origin(origin, host):
    """Origin must match Host, and Host must be a name a public site can't rebind (DNS rebinding)."""
    name = urlsplit(f"http://{host}").hostname or ""
    try:
        ipaddress.ip_address(name)
        trusted = True
    except ValueError:
        trusted = name == "localhost" or name.endswith(".local")
    return trusted and origin == f"http://{host}"


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=STATIC, **k)

    def log_message(self, fmt, *args):
        if "/api/status" not in (str(args[0]) if args else ""):
            super().log_message(fmt, *args)

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/status":
            return self._json(200, dict(laser.status(), version=VERSION))
        return super().do_GET()

    def do_POST(self):
        route = ROUTES.get(self.path)
        if route is None:
            return self._json(404, {"error": "unknown endpoint"})
        # Block cross-site requests: a web page elsewhere must not be able to drive the laser.
        origin = self.headers.get("Origin")
        if origin and not same_origin(origin, self.headers.get("Host", "")):
            return self._json(403, {"error": "cross-origin request refused"})
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self._json(415, {"error": "JSON body required"})
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._json(413, {"error": "request too large"})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            result = route(body)
            out = laser.status()
            if result is not None:
                out["result"] = result
            return self._json(200, out)
        except (ValueError, KeyError, TypeError, RuntimeError) as e:
            return self._json(400, dict(laser.status(), error=str(e)))
        except Exception as e:  # USB errors etc.
            traceback.print_exc()
            return self._json(500, dict(laser.status(), error=f"{type(e).__name__}: {e}"))


if __name__ == "__main__":
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"K40 web UI on http://{HOST}:{PORT}  (Ctrl-C to quit)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        laser.request_stop() if laser.busy() else None
