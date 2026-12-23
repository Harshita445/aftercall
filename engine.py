"""Durable, single-gateway sandbox controller; all effects cross HTTP."""
import json
import math
import os
import threading
import time
import uuid
from common import APIError, TOOLS, POLICIES, PROFILES, db, now, request
import telemetry
from receipt_check import checksum

TERMINAL = ("cancelled", "committed", "compensated")
RECOVERY_PENDING = ("approved","accepted","uncertain")
MAX_RECHECKS = 3

class Engine:
    def __init__(self, path, provider_url, scale=1):
        self.path, self.url, self.scale = path, provider_url.rstrip("/"), scale
        self.lock = threading.RLock()
        self.shutdown = threading.Event()
        self.agents = set()
        with db(path) as c:
            c.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS runs(
                id TEXT PRIMARY KEY, policy TEXT, profile TEXT, mode TEXT,
                state TEXT, started_at REAL, stopped_at REAL, deadline REAL,
                revision INTEGER DEFAULT 0, model TEXT, usage TEXT, error TEXT,
                trace TEXT DEFAULT '{}', finished_at REAL
            );
            CREATE TABLE IF NOT EXISTS actions(
                operation_id TEXT PRIMARY KEY, run_id TEXT REFERENCES runs(id), tool TEXT,
                ordinal INTEGER, dispatch TEXT DEFAULT 'queued', sent_at REAL,
                ack TEXT, observation TEXT DEFAULT 'unobserved', evidence TEXT,
                last_error TEXT, checks INTEGER DEFAULT 0, approval_id TEXT,
                approval_version INTEGER, approval_expires REAL, recovery TEXT
            );
            CREATE TABLE IF NOT EXISTS events(
                id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, at REAL,
                kind TEXT, operation_id TEXT, detail TEXT
            );
            """)
            # Additive migrations preserve prior locally saved receipts.
            for table, column, definition in (
                ("runs","recheck_count","INTEGER NOT NULL DEFAULT 0"),
                ("actions","cancel_attempts","INTEGER NOT NULL DEFAULT 0"),
                ("actions","next_cancel_at","REAL"),
                ("actions","next_check_at","REAL"),
                ("actions","recovery_deadline","REAL"),
            ):
                if column not in {row["name"] for row in c.execute(f"PRAGMA table_info({table})")}:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            # Fail closed after crash: never resume arbitrary agent dispatch.
            for r in c.execute("SELECT id FROM runs WHERE state IN ('planning','running')").fetchall():
                self._stop(c, r["id"], "gateway restart")
        self.worker = threading.Thread(target=self._worker, daemon=True, name="aftercall-reconciler")
        self.worker.start()

    def close(self):
        # No background thread may keep using SQLite after close returns.
        # A model request already in flight may take its configured timeout.
        self.shutdown.set()
        with self.lock:
            agents = tuple(self.agents)
        for thread in agents:
            thread.join()
        self.worker.join()

    def _event(self, c, run, kind, detail, op=None):
        c.execute("INSERT INTO events(run_id,at,kind,operation_id,detail) VALUES(?,?,?,?,?)",
                  (run, now(), kind, op, detail))
        c.execute("UPDATE runs SET revision=revision+1 WHERE id=?", (run,))

    def _run(self, c, run):
        result = c.execute("SELECT * FROM runs WHERE id=?", (run,)).fetchone()
        if not result:
            raise APIError(404, "run not found")
        return result

    def _action(self, c, run, op):
        r = c.execute("SELECT * FROM actions WHERE run_id=? AND operation_id=?", (run, op)).fetchone()
        if not r:
            raise APIError(404, "action not found")
        return r

    def _call(self, path, role="writer", payload=None):
        token = os.getenv("AFTERCALL_" + role.upper() + "_TOKEN", "local-sandbox-" + role)
        return request(self.url + path, "POST" if payload is not None else "GET", payload,
                       {"Authorization": "Bearer " + token, **telemetry.headers()}, timeout=12 if path=="/flush" else 1)

    def start(self, policy, profile, mode="scripted"):
        if policy not in POLICIES or profile not in PROFILES or mode not in ("scripted", "live"):
            raise APIError(400, "invalid policy, profile or mode")
        if mode == "live" and not telemetry.live_configured():
            raise APIError(400, "live model configuration missing")
        run = uuid.uuid4().hex
        with self.lock, db(self.path) as c:
            if self.shutdown.is_set():
                raise APIError(503, "gateway is shutting down")
            # Bounded admission prevents runaway local model threads/observer work.
            active = c.execute("SELECT COUNT(*) FROM runs WHERE finished_at IS NULL").fetchone()[0]
            if active >= 12:
                raise APIError(429, "active run limit reached; finish existing investigations")
            c.execute("INSERT INTO runs(id,policy,profile,mode,state,started_at) VALUES(?,?,?,?,'planning',?)",
                      (run, policy, profile, mode, now()))
            for i, tool in enumerate(TOOLS):
                c.execute("INSERT INTO actions(operation_id,run_id,tool,ordinal) VALUES(?,?,?,?)",
                          (f"{run}:{tool}", run, tool, i))
            self._event(c, run, "run.started", f"{mode} / {policy} / {profile}")
        # Register under the same lock used by close. A shutdown between the
        # durable insert and registration leaves a planning row for fail-closed restart.
        with self.lock:
            if self.shutdown.is_set():
                return run
            thread = threading.Thread(target=self._agent, args=(run, mode), daemon=True, name="aftercall-agent-"+run[:8])
            self.agents.add(thread)
            thread.start()
        return run

    def _agent(self, run, mode):
        try:
            op = "gen_ai.invoke_agent" if mode == "live" else "aftercall.scripted_run"
            with telemetry.span(op, "invoke_agent Aftercall sandbox", telemetry.ai_attrs(run, "invoke_agent",
                **{"gen_ai.agent.name": "Aftercall procurement agent", "aftercall.mode": mode}), root=True):
                with self.lock, db(self.path) as c:
                    c.execute("UPDATE runs SET trace=? WHERE id=?", (json.dumps(telemetry.headers()), run))
                plan, usage, model, call_ids = telemetry.plan(run) if mode == "live" else (list(TOOLS), {}, None, {})
                if self.shutdown.is_set():
                    return
                with self.lock, db(self.path) as c:
                    c.execute("UPDATE runs SET model=?,usage=? WHERE id=?", (model, json.dumps(usage), run))
                    if self._run(c, run)["state"] != "planning":
                        return
                    c.execute("UPDATE runs SET state='running' WHERE id=?", (run,))
                    self._event(c, run, "agent.plan", "Validated allowlisted tool sequence")
                for tool in plan:
                    if self.shutdown.is_set():
                        return
                    if not self.dispatch(run, tool, mode, call_ids.get(tool)):
                        return
                    self.shutdown.wait(.65*self.scale)
                with self.lock, db(self.path) as c:
                    if self._run(c, run)["state"] == "running":
                        c.execute("UPDATE runs SET state='dispatched', deadline=? WHERE id=?",
                                  (now()+6*self.scale, run))
                        self._event(c, run, "agent.finished", "Dispatch complete; external outcomes may still be pending")
        except Exception as exc:
            with self.lock, db(self.path) as c:
                if isinstance(exc,telemetry.ModelPlanRejected):
                    c.execute("UPDATE runs SET error=?,model=?,usage=? WHERE id=?",
                              (str(exc),exc.model,json.dumps(exc.usage),run))
                    self._event(c,run,"agent.plan_rejected",str(exc))
                else:
                    c.execute("UPDATE runs SET error=? WHERE id=?", (type(exc).__name__, run))
                    self._event(c, run, "agent.error", type(exc).__name__)
                self._stop(c, run, "agent failed")
        finally:
            try:
                telemetry.flush()
            finally:
                with self.lock:
                    self.agents.discard(threading.current_thread())

    def dispatch(self, run, tool, mode, call_id=None):
        op = f"{run}:{tool}"
        # The lock is held across the HTTP call. Stop linearizes after admitted dispatch.
        # Intent is separately committed before network I/O; no blind retry after a crash.
        with self.lock:
            with db(self.path) as c:
                r = self._run(c, run)
                a = self._action(c, run, op)
                if self.shutdown.is_set() or r["state"] != "running" or a["dispatch"] != "queued":
                    return False
                c.execute("UPDATE actions SET dispatch='intent',sent_at=? WHERE operation_id=?", (now(), op))
                self._event(c, run, "gateway.admitted", tool, op)
                profile = r["profile"]
            attrs = telemetry.ai_attrs(run, "execute_tool", **{"gen_ai.tool.name": tool, "aftercall.operation_id": op,
                       "gen_ai.tool.call.id": call_id, "gen_ai.tool.call.arguments": "{}", "aftercall.mode": mode})
            with telemetry.span("gen_ai.execute_tool" if mode == "live" else "aftercall.tool", "execute_tool "+tool, attrs) as s:
                try:
                    result = self._call("/dispatch", payload={"run_id": run, "operation_id": op,
                                                                    "tool": tool, "profile": profile})
                    acknowledged = result.get("accepted") is True and result.get("operation_id") == op
                    state = "accepted" if acknowledged else "uncertain"
                    error = None if acknowledged else "invalid dispatch acknowledgement"
                    if s:
                        s.set_data("gen_ai.tool.call.result", json.dumps(result))
                except APIError as exc:
                    state, error = "uncertain", exc.message
                    if s:
                        s.set_status("internal_error")
                        s.set_data("error.type", "ambiguous_dispatch")
                with db(self.path) as c:
                    c.execute("UPDATE actions SET dispatch=?,last_error=? WHERE operation_id=?", (state,error,op))
                    self._event(c, run, "gateway."+state, error or "Provider accepted job", op)
            return True

    def _stop(self, c, run, reason):
        r = self._run(c, run)
        if r["stopped_at"] is not None:
            return
        t = now()
        c.execute("UPDATE runs SET state='stopped',stopped_at=?,deadline=?,finished_at=NULL WHERE id=?",
                  (t, t+6*self.scale, run))
        c.execute("UPDATE actions SET dispatch='blocked' WHERE run_id=? AND dispatch='queued'", (run,))
        self._event(c, run, "gateway.barrier_closed", reason)

    def stop(self, run):
        with db(self.path) as c:
            trace = json.loads(self._run(c, run)["trace"])
        with telemetry.span("aftercall.stop", "close dispatch barrier",
                            {"aftercall.run_id":run, "gen_ai.conversation.id":run}, parent=trace, root=True):
            with self.lock, db(self.path) as c:
                self._stop(c, run, "operator requested stop")
        return self.receipt(run)

    def recheck(self, run):
        """Explicit read-only continuation; never reopen the dispatch barrier."""
        with self.lock, db(self.path) as c:
            r=self._run(c,run)
            if (r["policy"]!="verified" or not r["stopped_at"] or r["finished_at"] is None
                    or r["recheck_count"]>=MAX_RECHECKS):
                raise APIError(409,"read-only recheck unavailable or limit reached")
            unresolved=c.execute("""SELECT COUNT(*) FROM actions WHERE run_id=?
                AND dispatch IN ('intent','accepted','uncertain') AND observation NOT IN ('committed','cancelled','compensated')""",(run,)).fetchone()[0]
            active=c.execute("SELECT COUNT(*) FROM actions WHERE run_id=? AND recovery IN ('approved','accepted','uncertain')",(run,)).fetchone()[0]
            if not unresolved or active:
                raise APIError(409,"no settled unresolved effects to recheck")
            c.execute("UPDATE runs SET recheck_count=recheck_count+1,deadline=?,finished_at=NULL WHERE id=?",
                      (now()+6*self.scale,run))
            c.execute("UPDATE actions SET next_check_at=NULL WHERE run_id=?",(run,))
            self._event(c,run,"operator.recheck","New bounded observation-only window; barrier remains closed")
        return self.receipt(run)

    def _worker(self):
        while not self.shutdown.wait(.12*self.scale):
            try:
                with db(self.path) as c:
                    runs = [dict(r) for r in c.execute("SELECT * FROM runs WHERE state IN ('stopped','dispatched') AND finished_at IS NULL")]
                for r in runs:
                    try:
                        self._reconcile(r)
                    except Exception as exc:
                        # One malformed or failing run must not starve other runs.
                        print("reconciliation run:", type(exc).__name__, flush=True)
                # Compensation is a separate lifecycle; confirmed run receipts
                # must not prevent recovery readback, including after restart.
                with db(self.path) as c:
                    active=[dict(x) for x in c.execute("""SELECT a.*,r.trace FROM actions a JOIN runs r ON a.run_id=r.id
                        WHERE a.recovery IN ('approved','accepted','uncertain')""")]
                for a in active:
                    if not a["next_check_at"] or now()>=a["next_check_at"]:
                        with telemetry.span("aftercall.recovery_reconcile","verify compensation",
                              {"aftercall.run_id":a["run_id"],"aftercall.operation_id":a["operation_id"]},
                              parent=json.loads(a["trace"]),root=True):
                            self._observe(a["run_id"],a)
                    with self.lock, db(self.path) as c:
                        fresh=self._action(c,a["run_id"],a["operation_id"])
                        if fresh["recovery"] in RECOVERY_PENDING and fresh["recovery_deadline"] and now()>=fresh["recovery_deadline"]:
                            c.execute("UPDATE actions SET recovery='unresolved',observation='unknown',next_check_at=NULL WHERE operation_id=?",(a["operation_id"],))
                            self._event(c,a["run_id"],"recovery.unresolved","Readback deadline expired; manual review, no automatic replay",a["operation_id"])
            except Exception as exc:
                print("reconciliation worker:", type(exc).__name__, flush=True)

    def _reconcile(self, r):
        run = r["id"]
        with db(self.path) as c:
            actions = [dict(a) for a in c.execute(
                "SELECT * FROM actions WHERE run_id=? AND dispatch IN ('intent','accepted','uncertain')", (run,))]
        with telemetry.span("aftercall.reconcile", "post-stop reconciliation",
                            {"aftercall.run_id": run, "aftercall.policy": r["policy"],
                             "gen_ai.conversation.id": run}, parent=json.loads(r["trace"]), root=True):
            # Containment must precede inspection. Interleaving status reads with
            # cancellation delayed subsequent cancellation in the first ablation.
            for a in actions:
                if (r["stopped_at"] and r["policy"] != "stop_only" and r["recheck_count"]==0
                    and a["cancel_attempts"]<3 and (not a["ack"] or a["ack"].startswith("unknown:"))
                    and (not a["next_cancel_at"] or now()>=a["next_cancel_at"])):
                    self._cancel(run, a)
            for a in actions:
                if (r["policy"] == "verified" and a["observation"] not in TERMINAL
                        and a["recovery"] not in RECOVERY_PENDING
                        and (not a["next_check_at"] or now()>=a["next_check_at"])):
                    self._observe(run, a)
            expired = now() >= r["deadline"]
            with self.lock, db(self.path) as c:
                remaining = c.execute("""SELECT COUNT(*) FROM actions WHERE run_id=?
                    AND dispatch IN ('intent','accepted','uncertain') AND observation NOT IN ('cancelled','committed','compensated')""",
                    (run,)).fetchone()[0]
                pending_cancel=c.execute("""SELECT COUNT(*) FROM actions WHERE run_id=? AND cancel_attempts<3
                    AND ack LIKE 'unknown:%' AND dispatch IN ('intent','accepted','uncertain')""",(run,)).fetchone()[0]
                if expired or (r["policy"] == "verified" and remaining == 0 and (not pending_cancel or r["recheck_count"])):
                    if self._run(c, run)["stopped_at"] != r["stopped_at"]:
                        return
                    if expired and r["policy"] == "verified":
                        c.execute("""UPDATE actions SET observation='unknown' WHERE run_id=?
                        AND dispatch IN ('intent','accepted','uncertain') AND observation NOT IN ('cancelled','committed','compensated')""", (run,))
                    c.execute("UPDATE runs SET finished_at=? WHERE id=?", (now(), run))
                    self._event(c, run, "receipt.settled", f"{remaining} unverified operations")

    def _cancel(self, run, a):
        op = a["operation_id"]
        with telemetry.span("aftercall.cancel", a["tool"], {"aftercall.run_id": run, "aftercall.operation_id": op}):
            try:
                ack = self._call("/cancel", payload={"run_id": run, "operation_id": op})["ack"]
                if ack not in ("accepted","too_late","unsupported"):
                    raise APIError(502,"invalid cancel acknowledgement")
            except (APIError, KeyError) as exc:
                ack = "unknown:" + str(exc.status if isinstance(exc,APIError) else 502)
            with self.lock, db(self.path) as c:
                attempts=self._action(c,run,op)["cancel_attempts"]+1
                c.execute("UPDATE actions SET ack=?,cancel_attempts=?,next_cancel_at=? WHERE operation_id=?",
                          (ack,attempts,now()+.2*self.scale*2**(attempts-1) if ack.startswith("unknown:") else None,op))
                self._event(c, run, "provider.cancel_ack", ack + " (not terminal evidence)", op)

    def _observe(self, run, a):
        op = a["operation_id"]
        with telemetry.span("aftercall.observe", a["tool"], {"aftercall.run_id": run, "aftercall.operation_id": op}) as s:
            try:
                evidence = self._call(f"/status/{run}/{op}", role="observer")
                if (evidence["operation_id"] != op or evidence["run_id"] != run or
                    evidence["resource"] != f"sandbox/{run}/{a['tool']}" or evidence["tool"] != a["tool"]):
                    raise APIError(409, "evidence scope mismatch")
                obs, error = evidence["state"], None
                if obs not in ("pending", *TERMINAL):
                    raise APIError(409, "invalid provider state")
                if (evidence.get("source")!="sandbox-provider-ledger" or type(evidence.get("version")) is not int
                    or evidence["version"]<1 or type(evidence.get("reversible")) not in (bool,int)
                    or evidence["reversible"] not in (0,1)
                    or not isinstance(evidence.get("observed_at"),(int,float)) or not math.isfinite(evidence["observed_at"])
                    or abs(now()-evidence["observed_at"])>5):
                    raise APIError(409,"invalid or stale provider evidence")
                for field in ("accepted_at","committed_at","cancelled_at","compensated_at"):
                    value=evidence[field]
                    if value is not None and (not isinstance(value,(int,float)) or not math.isfinite(value)):
                        raise APIError(409,"invalid evidence timestamp")
                if evidence["accepted_at"] is None or (obs in ("committed","compensated") and evidence["committed_at"] is None) or (obs=="cancelled" and evidence["cancelled_at"] is None) or (obs=="compensated" and evidence["compensated_at"] is None):
                    raise APIError(409,"missing terminal evidence timestamp")
                if s:
                    s.set_data("aftercall.observed_state", obs)
                    s.set_data("aftercall.provider_version", evidence["version"])
                    with db(self.path) as c:
                        stop_time = self._run(c, run)["stopped_at"]
                    if stop_time and evidence.get("committed_at"):
                        s.set_data("aftercall.committed_after_stop", evidence["committed_at"] > stop_time)
                        s.set_data("aftercall.commit_minus_stop_ms", (evidence["committed_at"]-stop_time)*1000)
            except (APIError, KeyError, TypeError, ValueError) as exc:
                evidence, obs, error = None, "unknown", str(exc)
            with self.lock, db(self.path) as c:
                fresh = self._action(c, run, op)
                previous = json.loads(fresh["evidence"]) if fresh["evidence"] else None
                recovery=fresh["recovery"]
                if previous and evidence and (evidence["version"]<previous["version"] or
                        (evidence["version"]==previous["version"] and evidence["state"]!=previous["state"]) or
                        (previous["state"]=="cancelled" and evidence["state"]!="cancelled") or
                        (previous["state"]=="compensated" and evidence["state"]!="compensated") or
                        (previous["state"]=="committed" and evidence["state"] not in ("committed","compensated"))):
                    error="stale or contradictory evidence"; evidence=None; obs="unknown"
                next_check=now()+(.25*self.scale if obs=="unknown" else .12*self.scale)
                if not evidence:
                    # Preserve historical readback, but never claim it describes the
                    # current outcome of an ambiguous new compensation.
                    current="unknown" if recovery in RECOVERY_PENDING or fresh["observation"] not in TERMINAL else fresh["observation"]
                    c.execute("UPDATE actions SET observation=?,checks=checks+1,last_error=?,next_check_at=? WHERE operation_id=?",
                              (current,error,next_check,op))
                    if fresh["observation"]!=current:
                        self._event(c,run,"observer."+current,error or "No authoritative evidence",op)
                    return
                if recovery in (*RECOVERY_PENDING,"unresolved"):
                    if obs=="compensated" and evidence.get("approval_id")==fresh["approval_id"]:
                        recovery="verified"; self._event(c,run,"recovery.verified","Matching approval independently verified",op)
                    elif obs=="compensated":
                        recovery="conflict"; self._event(c,run,"recovery.conflict","Compensated under another approval; manual review",op)
                    else:
                        obs="unknown"; error="Compensation outcome not independently confirmed"
                c.execute("""UPDATE actions SET observation=?,evidence=?,last_error=?,checks=checks+1,next_check_at=?,recovery=? WHERE operation_id=?""",
                          (obs,json.dumps(evidence),error,next_check,recovery,op))
                if fresh["observation"] != obs:
                    self._event(c, run, "observer."+obs, error or "Independent provider ledger", op)

    def approve(self, run, op, version):
        with self.lock:
            with db(self.path) as c:
                r, a = self._run(c, run), self._action(c, run, op)
                if not r["stopped_at"] or r["policy"] != "verified" or not a["evidence"]:
                    raise APIError(409, "recovery requires stopped run and verified evidence")
                evidence = json.loads(a["evidence"])
                if a["observation"] != "committed" or not evidence["reversible"] or version != evidence["version"]:
                    raise APIError(409, "not eligible or stale evidence")
                if a["recovery"] not in (None,"rejected"):
                    raise APIError(409,"previous approval requires readback or manual review")
                # A new explicit approval gets a new identity, never silently renews one.
                approval=uuid.uuid4().hex
                expiry=now()+120
                c.execute("""UPDATE actions SET approval_id=?,approval_version=?,approval_expires=?,recovery='approved',
                             recovery_deadline=?,next_check_at=NULL WHERE operation_id=?""",
                             (approval,version,expiry,now()+6*self.scale,op))
                self._event(c, run, "operator.approved", f"Provider version {version}", op)
            with telemetry.span("aftercall.compensate", a["tool"], {"aftercall.run_id": run, "aftercall.operation_id": op},
                                parent=json.loads(r["trace"]), root=True):
                try:
                    self._call("/compensate", payload={"run_id": run, "operation_id": op, "version": version,
                         "resource": evidence["resource"], "approval_id": approval, "expires_at": expiry})
                    outcome = "accepted"
                except APIError as exc:
                    outcome = "uncertain" if exc.status >= 500 else "rejected"
                with db(self.path) as c:
                    c.execute("UPDATE actions SET recovery=?,next_check_at=NULL WHERE operation_id=?", (outcome, op))
                    self._event(c, run, "recovery."+outcome, "Awaiting independent readback", op)
                self._observe(run, dict(a))
        return self.receipt(run)

    def receipt(self, run):
        with db(self.path) as c:
            r = dict(self._run(c, run))
            r["usage"] = json.loads(r["usage"] or "{}")
            trace = json.loads(r.pop("trace"))
            r["trace_id"] = trace.get("sentry-trace", "").split("-")[0] or None
            actions = []
            for row in c.execute("SELECT * FROM actions WHERE run_id=? ORDER BY ordinal", (run,)):
                a = dict(row)
                e = json.loads(a["evidence"]) if a["evidence"] else None
                a["evidence"] = e
                a["late_commit"] = bool(e and e["committed_at"] and r["stopped_at"] and e["committed_at"] > r["stopped_at"])
                a["recoverable"] = bool(r["stopped_at"] and e and e["reversible"] and a["observation"] == "committed" and a["recovery"] in (None,"rejected"))
                actions.append(a)
            events = [dict(x) for x in c.execute("SELECT * FROM events WHERE run_id=? ORDER BY id", (run,))]
        result={"schema_version": 2, "run": r, "actions": actions, "events": events,
                "recheck_available":bool(r["policy"]=="verified" and r["stopped_at"] and r["finished_at"]
                 and r["recheck_count"]<MAX_RECHECKS and any(a["dispatch"] in ("intent","accepted","uncertain") and a["observation"] not in TERMINAL for a in actions)
                 and not any(a["recovery"] in RECOVERY_PENDING for a in actions)),
                "summary": {"blocked": sum(a["dispatch"]=="blocked" for a in actions),
                            "unresolved": sum(a["dispatch"] in ("intent","accepted","uncertain") and a["observation"] not in TERMINAL for a in actions),
                            "late_commits": sum(a["late_commit"] for a in actions),
                            "confirmed_cancelled": sum(a["observation"]=="cancelled" for a in actions),
                            "confirmed_compensated": sum(a["observation"]=="compensated" for a in actions),
                            "recovery_pending":sum(a["recovery"] in RECOVERY_PENDING for a in actions)}}
        result["checksum"]={"algorithm":"SHA-256 canonical JSON (unsigned)","sha256":checksum(result)}
        return result

    def list_runs(self):
        """Local incident index; intentionally excludes prompts, credentials and provider payloads."""
        with db(self.path) as c:
            rows=c.execute("""SELECT r.id,r.policy,r.profile,r.mode,r.state,r.started_at,r.stopped_at,r.finished_at,r.revision,
                SUM(CASE WHEN a.dispatch IN ('intent','accepted','uncertain') AND a.observation NOT IN ('cancelled','committed','compensated') THEN 1 ELSE 0 END) unresolved
                FROM runs r LEFT JOIN actions a ON r.id=a.run_id GROUP BY r.id ORDER BY r.started_at DESC LIMIT 30""").fetchall()
            return [dict(r) for r in rows]
