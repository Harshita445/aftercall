import argparse
import mimetypes
import os
from pathlib import Path
from http.server import ThreadingHTTPServer
from common import APIError, Handler, POLICIES, PROFILES
from engine import Engine
import telemetry

STATIC = Path(__file__).parent / "static"

def make_handler(engine):
    class GatewayHandler(Handler):
        def end_headers(self):
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            super().end_headers()

        def payload(self, schema, optional=()):
            data = self.body()
            if set(data) - set(schema) or set(schema) - set(optional) - set(data):
                raise APIError(400, "unexpected or missing parameters")
            for key, value in data.items():
                if type(value) is not schema[key] or (isinstance(value, str) and not 1 <= len(value) <= 256):
                    raise APIError(400, "invalid parameter type or length")
            return data

        def local_guard(self):
            # Local demo is not an authenticated multi-tenant service. Prevent
            # browser cross-origin actions and DNS-rebinding Host values.
            host=self.headers.get("Host","").lower()
            allowed={f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"}
            if host not in allowed:
                raise APIError(403,"non-local host denied")
            origin=self.headers.get("Origin")
            if origin and origin not in {f"http://{x}" for x in allowed}:
                raise APIError(403,"cross-origin request denied")
            if self.headers.get("Sec-Fetch-Site")=="cross-site":
                raise APIError(403,"cross-site request denied")
            if self.command=="POST" and self.headers.get("Content-Type","").split(";")[0].strip().lower()!="application/json":
                raise APIError(415,"JSON request required")

        def do_GET(self):
            try:
                self.local_guard()
            except APIError as exc:
                self.respond({"error":exc.message},exc.status)
                return
            if self.path in ("/", "/style.css", "/app.js", "/motion.js", "/three.module.js", "/three.core.js", "/trace3d.js", "/ibm-plex-sans-latin-400-normal.woff2", "/ibm-plex-sans-latin-500-normal.woff2", "/ibm-plex-sans-latin-600-normal.woff2", "/ibm-plex-sans-latin-700-normal.woff2", "/ibm-plex-mono-latin-400-normal.woff2", "/ibm-plex-mono-latin-500-normal.woff2"):
                filename = "index.html" if self.path == "/" else self.path[1:]
                body = (STATIC / filename).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", (mimetypes.guess_type(filename)[0] or "text/plain") + "; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            self.handle_api()

        def route(self):
            self.local_guard()
            if self.command == "GET":
                if self.path == "/api/health":
                    try:
                        provider = engine._call("/health")
                    except APIError:
                        raise APIError(503, "provider unavailable")
                    if not isinstance(provider, dict) or provider.get("ok") is not True:
                        raise APIError(503, "provider unhealthy")
                    return {"ok": True, "gateway": "ready", "provider": "ready", "sandbox": True}
                if self.path == "/api/config":
                    return {"policies": POLICIES, "profiles": PROFILES, "live_model": telemetry.live_configured(),
                            "model_name":os.getenv("AFTERCALL_MODEL"),"model_provider":os.getenv("AFTERCALL_MODEL_PROVIDER"),
                            "sentry_configured": bool(telemetry.sdk), "sandbox": True}
                if self.path.startswith("/api/runs/"):
                    return engine.receipt(self.path.split("/")[-1])
                if self.path=="/api/runs":
                    return {"runs":engine.list_runs()}
            if self.command == "POST":
                if self.path == "/api/flush":
                    self.payload({})
                    engine._call("/flush", payload={})
                    telemetry.flush()
                    return {"sdk_configured":bool(telemetry.sdk),"flush_requested":True,"ingestion_verified":False}
                if self.path == "/api/start":
                    data = self.payload({"policy":str,"profile":str,"mode":str}, optional=("mode",))
                    run = engine.start(data["policy"], data["profile"], data.get("mode", "scripted"))
                    return {"run_id": run}
                if self.path == "/api/stop":
                    data = self.payload({"run_id":str})
                    return engine.stop(data["run_id"])
                if self.path == "/api/recover":
                    data = self.payload({"run_id":str,"operation_id":str,"version":int})
                    return engine.approve(data["run_id"], data["operation_id"], data["version"])
                if self.path == "/api/recheck":
                    data = self.payload({"run_id":str})
                    return engine.recheck(data["run_id"])
            raise APIError(404, "not found")
    return GatewayHandler

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--db", default="gateway.sqlite3")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--provider", default="http://127.0.0.1:8766")
    p.add_argument("--scale", type=float, default=1)
    a = p.parse_args()
    telemetry.init("aftercall-gateway")
    engine = Engine(a.db, a.provider, a.scale)
    server = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(engine))
    print(f"Aftercall listening at http://127.0.0.1:{a.port}", flush=True)
    try:
        server.serve_forever()
    finally:
        engine.close()
        server.server_close()
        telemetry.flush()

if __name__ == "__main__":
    main()
