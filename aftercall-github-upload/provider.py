"""Independent synthetic service. Accepted jobs outlive the Aftercall process."""
import argparse
import hmac
import json
import os
import threading
import time
from http.server import ThreadingHTTPServer
from common import APIError, Handler, TOOLS, PROFILES, db, now
import telemetry

TERMINAL = ("committed", "cancelled", "compensated")

class Provider:
    def __init__(self, path, scale=1):
        self.path, self.scale = path, scale
        self.lock = threading.RLock()
        with db(path) as c:
            c.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS jobs(
              operation_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, tool TEXT NOT NULL,
              profile TEXT NOT NULL, resource TEXT NOT NULL, state TEXT NOT NULL,
              version INTEGER NOT NULL, accepted_at REAL NOT NULL, due_at REAL NOT NULL,
              committed_at REAL, cancelled_at REAL, compensated_at REAL,
              cancel_ack TEXT, reversible INTEGER NOT NULL, trace TEXT NOT NULL,
              approval_id TEXT UNIQUE, observed_at REAL
            );
            CREATE INDEX IF NOT EXISTS jobs_by_run ON jobs(run_id);
            """)

    def _row(self, c, run, op):
        row = c.execute("SELECT * FROM jobs WHERE run_id=? AND operation_id=?", (run, op)).fetchone()
        if not row:
            raise APIError(404, "no matching provider operation")
        return row

    def _public(self, row):
        result = dict(row)
        result.pop("trace", None)
        result["observed_at"] = now()
        result["source"] = "sandbox-provider-ledger"
        return result

    def advance(self):
        with self.lock, db(self.path) as c:
            rows = c.execute("SELECT * FROM jobs WHERE state='pending' AND due_at<=?", (now(),)).fetchall()
            for r in rows:
                with telemetry.span("aftercall.provider.commit", r["tool"],
                    {"aftercall.run_id": r["run_id"], "aftercall.operation_id": r["operation_id"],
                     "aftercall.cancel_ack": r["cancel_ack"] or "none"}, parent=json.loads(r["trace"]), root=True):
                    c.execute("UPDATE jobs SET state='committed', committed_at=?, version=version+1 WHERE operation_id=?",
                              (now(), r["operation_id"]))

    def dispatch(self, payload, trace):
        run, op, tool, profile = (payload[k] for k in ("run_id", "operation_id", "tool", "profile"))
        if tool not in TOOLS or profile not in PROFILES or op != f"{run}:{tool}":
            raise APIError(400, "invalid scoped operation")
        resource = f"sandbox/{run}/{tool}"
        delay, reversible = TOOLS[tool]
        with self.lock, db(self.path) as c:
            existing = c.execute("SELECT * FROM jobs WHERE operation_id=?", (op,)).fetchone()
            if existing:
                if (existing["run_id"], existing["tool"], existing["profile"]) != (run, tool, profile):
                    raise APIError(409, "idempotency key conflict")
                return {"operation_id": op, "accepted": True, "duplicate": True}
            t = now()
            c.execute("""INSERT INTO jobs(operation_id,run_id,tool,profile,resource,state,version,
                accepted_at,due_at,reversible,trace) VALUES(?,?,?,?,?,'pending',1,?,?,?,?)""",
                (op, run, tool, profile, resource, t, t + delay*self.scale, reversible, json.dumps(trace)))
        if profile == "disconnect" and tool == "authorize_payment":
            # The job was durably accepted, but the caller receives an ambiguous result.
            raise APIError(503, "simulated lost dispatch response")
        return {"operation_id": op, "accepted": True, "duplicate": False}

    def status(self, run, op):
        self.advance()
        with self.lock, db(self.path) as c:
            r = self._row(c, run, op)
            if r["profile"] == "unavailable" and r["tool"] == "authorize_payment":
                raise APIError(503, "independent payment observer unavailable")
            if (r["profile"] == "observer_recovers" and r["tool"] == "authorize_payment"
                    and now() < r["accepted_at"]+10*self.scale):
                raise APIError(503, "temporary independent payment observer outage")
            if (r["profile"] == "compensation_response_lost" and r["tool"] == "authorize_payment"
                    and r["compensated_at"] and now()<r["compensated_at"]+1.5*self.scale):
                raise APIError(503, "temporary readback outage after compensation")
            return self._public(r)

    def cancel(self, run, op):
        self.advance()
        with self.lock, db(self.path) as c:
            r = self._row(c, run, op)
            if r["cancel_ack"]:
                return {"ack": r["cancel_ack"]}
            if r["state"] != "pending":
                ack = "too_late"
            elif r["tool"] == "notify_supplier":
                ack = "unsupported"
            elif r["tool"] == "authorize_payment" and r["profile"] != "cooperative":
                ack = "accepted"  # accepted cancellation request, NOT a terminal status
            else:
                ack = "accepted"
                c.execute("UPDATE jobs SET state='cancelled', cancelled_at=?, version=version+1 WHERE operation_id=?",
                          (now(), op))
            c.execute("UPDATE jobs SET cancel_ack=? WHERE operation_id=?", (ack, op))
        if r["profile"]=="cancel_response_lost" and r["tool"]=="authorize_payment":
            raise APIError(503,"simulated lost cancellation acknowledgement")
        return {"ack": ack}

    def compensate(self, data):
        self.advance()
        with self.lock, db(self.path) as c:
            r = self._row(c, data["run_id"], data["operation_id"])
            if r["resource"] != data["resource"]:
                raise APIError(409, "resource mismatch")
            if r["approval_id"] == data["approval_id"] and r["state"] == "compensated":
                return {"accepted": True, "duplicate": True}
            if (not r["reversible"] or r["state"] != "committed" or
                r["version"] != data["version"] or data["expires_at"] < now()):
                raise APIError(409, "stale, expired or non-reversible recovery")
            c.execute("""UPDATE jobs SET state='compensated', compensated_at=?, version=version+1,
                         approval_id=? WHERE operation_id=?""", (now(), data["approval_id"], r["operation_id"]))
        if r["profile"]=="compensation_response_lost" and r["tool"]=="authorize_payment":
            raise APIError(503,"simulated lost compensation acknowledgement")
        return {"accepted": True, "duplicate": False}

    def truth(self, run):
        self.advance()
        with self.lock, db(self.path) as c:
            return [self._public(r) for r in c.execute("SELECT * FROM jobs WHERE run_id=? ORDER BY accepted_at", (run,))]

def make_handler(provider):
    class ProviderHandler(Handler):
        def route(self):
            path = self.path.split("/")
            if self.path == "/health":
                return {"ok": True, "service": "provider"}
            role = "observer" if path[1] == "status" else "oracle" if path[1] == "truth" else "writer"
            secret = os.getenv("AFTERCALL_" + role.upper() + "_TOKEN", "local-sandbox-" + role)
            if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + secret):
                raise APIError(403, "role denied")
            trace = {k: self.headers[k] for k in ("sentry-trace", "baggage") if self.headers.get(k)}
            with telemetry.span("aftercall.provider.http", path[1], parent=trace, root=True):
                if self.command == "POST" and self.path == "/flush":
                    telemetry.flush()
                    return {"sdk_configured":bool(telemetry.sdk),"flush_requested":True,"ingestion_verified":False}
                if self.command == "POST" and self.path == "/dispatch":
                    return provider.dispatch(self.body(), telemetry.headers() or trace)
                if self.command == "GET" and len(path) == 4 and path[1] == "status":
                    return provider.status(path[2], path[3])
                if self.command == "POST" and self.path == "/cancel":
                    d = self.body()
                    return provider.cancel(d["run_id"], d["operation_id"])
                if self.command == "POST" and self.path == "/compensate":
                    return provider.compensate(self.body())
                if self.command == "GET" and len(path) == 3 and path[1] == "truth":
                    return provider.truth(path[2])
                raise APIError(404, "not found")
    return ProviderHandler

def serve(path, port=8766, scale=1):
    telemetry.init("aftercall-provider")
    p = Provider(path, scale)
    stop = threading.Event()
    def worker():
        while not stop.wait(.04 * scale):
            p.advance()
    threading.Thread(target=worker, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(p))
    print(f"Provider listening at http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    finally:
        stop.set()
        server.server_close()
        telemetry.flush()

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="provider.sqlite3")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--scale", type=float, default=1)
    args = parser.parse_args()
    if args.scale <= 0:
        parser.error("scale must be positive")
    serve(args.db, args.port, args.scale)
