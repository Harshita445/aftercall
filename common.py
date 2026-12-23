"""Small dependency-free transport and SQLite helpers for the sandbox."""
import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler

TOOLS = {
    "reserve_inventory": (1.7, True),
    "create_order": (2.4, True),
    "authorize_payment": (3.1, True),
    "notify_supplier": (1.0, False),
    "request_shipment": (2.0, True),
}
BASE_PROFILES = ("race", "cooperative", "unavailable", "disconnect")
PROFILES = (*BASE_PROFILES, "observer_recovers", "cancel_response_lost", "compensation_response_lost")
POLICIES = ("stop_only", "cancel_only", "verified")

class APIError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message
        super().__init__(message)

@contextmanager
def db(path):
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()

def now():
    return time.time()

def request(url, method="GET", data=None, headers=None, timeout=2):
    hdr = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 headers=hdr, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            message = json.load(exc).get("error", "HTTP error")
        except Exception:
            message = "HTTP error"
        raise APIError(exc.code, message) from exc
    except (OSError, urllib.error.URLError) as exc:
        raise APIError(503, "transport unavailable; outcome uncertain") from exc
    except (ValueError, UnicodeError) as exc:
        raise APIError(502, "invalid provider response; outcome uncertain") from exc

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def body(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 <= n <= 32768:
                raise ValueError()
            obj = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(obj, dict):
                raise ValueError()
            return obj
        except (ValueError, TypeError):
            raise APIError(400, "invalid JSON body")

    def respond(self, obj, status=200):
        body = json.dumps(obj, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def handle_api(self):
        try:
            self.respond(self.route())
        except APIError as exc:
            self.respond({"error": exc.message}, exc.status)
        except (KeyError, ValueError, TypeError):
            self.respond({"error": "invalid parameters"}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_GET = do_POST = handle_api

