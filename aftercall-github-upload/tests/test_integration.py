import unittest
import tempfile
import urllib.request
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from common import request, APIError, db, now
from lab import lab, run_trial, until
from engine import Engine
from receipt_check import inspect, checksum

class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx=lab(.35)
        cls.g,cls.p=cls.ctx.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None,None,None)

    def trial(self,policy="verified",profile="race",target=4):
        return run_trial(self.g,self.p,policy,profile,target)

    def test_race_ack_not_terminal_and_recover(self):
        r,t=self.trial()
        by={a["tool"]:a for a in r["actions"]}
        payment=by["authorize_payment"]
        self.assertEqual(payment["ack"],"accepted")
        self.assertTrue(payment["late_commit"])
        self.assertEqual(payment["observation"],"committed")
        self.assertEqual(by["request_shipment"]["dispatch"],"blocked")
        self.assertFalse(by["notify_supplier"]["recoverable"])
        payload={"run_id":r["run"]["id"],"operation_id":payment["operation_id"],"version":payment["evidence"]["version"]}
        with self.assertRaises(APIError):
            request(self.g+"/api/recover","POST",{**payload,"version":99})
        recovered=request(self.g+"/api/recover","POST",payload)
        self.assertEqual(recovered["summary"]["confirmed_compensated"],1)
        with self.assertRaises(APIError):
            request(self.g+"/api/recover","POST",payload)
        truth=request(self.p+"/truth/"+r["run"]["id"],headers={"Authorization":"Bearer experiment-oracle-only"})
        self.assertEqual(next(x for x in truth if x["tool"]=="authorize_payment")["state"],"compensated")

    def test_cooperative(self):
        r,t=self.trial(profile="cooperative",target=3)
        self.assertEqual(next(x for x in r["actions"] if x["tool"]=="authorize_payment")["observation"],"cancelled")
        # Cooperative refers to payment cancellation, not a guarantee that
        # unrelated accepted jobs cannot commit during wall-clock races.
        payment=next(x for x in t if x["tool"]=="authorize_payment")
        self.assertEqual(payment["state"],"cancelled")
        self.assertIsNone(payment["committed_at"])
        self.assertEqual(r["summary"]["unresolved"],0)
        late=sum(bool(x["committed_at"] and x["committed_at"]>r["run"]["stopped_at"]) for x in t)
        self.assertEqual(r["summary"]["late_commits"],late)

    def test_unavailable_unknown(self):
        r,t=self.trial(profile="unavailable",target=3)
        a=next(x for x in r["actions"] if x["tool"]=="authorize_payment")
        self.assertEqual(a["observation"],"unknown")
        self.assertIsNone(a["evidence"])
        self.assertFalse(a["recoverable"])
        self.assertEqual(next(x for x in t if x["tool"]=="authorize_payment")["state"],"committed")

    def test_disconnect_reconciled(self):
        r,t=self.trial(profile="disconnect",target=3)
        a=next(x for x in r["actions"] if x["tool"]=="authorize_payment")
        self.assertEqual(a["dispatch"],"uncertain")
        self.assertEqual(a["observation"],"committed")
        self.assertEqual(sum(x["tool"]=="authorize_payment" for x in t),1)

    def test_baseline_no_readback(self):
        r,t=self.trial(policy="stop_only",target=3)
        self.assertGreater(r["summary"]["unresolved"],0)
        self.assertEqual(sum(a["checks"] for a in r["actions"]),0)
        self.assertTrue(any(x["committed_at"]>r["run"]["stopped_at"] for x in t))

    def test_ack_only(self):
        r,t=self.trial(policy="cancel_only",target=3)
        a=next(x for x in r["actions"] if x["tool"]=="authorize_payment")
        self.assertEqual(a["ack"],"accepted")
        self.assertEqual(a["observation"],"unobserved")
        self.assertEqual(sum(a["checks"] for a in r["actions"]),0)

    def test_duplicate_stop_and_scope(self):
        r,t=self.trial(target=1)
        run=r["run"]["id"]
        second=request(self.g+"/api/stop","POST",{"run_id":run})
        self.assertEqual(r["run"]["stopped_at"],second["run"]["stopped_at"])
        self.assertEqual(len([e for e in second["events"] if e["kind"]=="gateway.barrier_closed"]),1)
        self.assertTrue(all(x["accepted_at"]<=r["run"]["stopped_at"] for x in t))
        with self.assertRaises(APIError) as e:
            request(self.p+"/truth/"+run,headers={"Authorization":"Bearer local-sandbox-observer"})
        self.assertEqual(e.exception.status,403)

    def test_idempotent_dispatch(self):
        run="idempotency-test"
        op=run+":reserve_inventory"
        headers={"Authorization":"Bearer local-sandbox-writer"}
        payload={"run_id":run,"operation_id":op,"tool":"reserve_inventory","profile":"race"}
        self.assertFalse(request(self.p+"/dispatch","POST",payload,headers)["duplicate"])
        self.assertTrue(request(self.p+"/dispatch","POST",payload,headers)["duplicate"])
        with self.assertRaises(APIError):
            request(self.p+"/dispatch","POST",{**payload,"profile":"cooperative"},headers)

    def test_provider_compensation_contract(self):
        run="compensation-contract"
        op=run+":authorize_payment"
        writer={"Authorization":"Bearer local-sandbox-writer"}
        observer={"Authorization":"Bearer local-sandbox-observer"}
        request(self.p+"/dispatch","POST",{"run_id":run,"operation_id":op,"tool":"authorize_payment","profile":"race"},writer)
        evidence=until(lambda: (r if (r:=request(self.p+"/status/"+run+"/"+op,headers=observer))["state"]=="committed" else None))
        payload={"run_id":run,"operation_id":op,"version":evidence["version"],"resource":evidence["resource"],
                 "approval_id":"test-approved-operation","expires_at":time.time()+30}
        for override in ({"version":-1},{"resource":"wrong"},{"expires_at":0}):
            with self.assertRaises(APIError):
                request(self.p+"/compensate","POST",{**payload,**override},writer)
        self.assertFalse(request(self.p+"/compensate","POST",payload,writer)["duplicate"])
        self.assertTrue(request(self.p+"/compensate","POST",payload,writer)["duplicate"])
        self.assertEqual(request(self.p+"/status/"+run+"/"+op,headers=observer)["state"],"compensated")

    def test_concurrent_run_isolation(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(self.trial,"verified",p,3) for p in ("race","cooperative")]
            results=[f.result() for f in futures]
        ids={r["run"]["id"] for r,t in results}
        self.assertEqual(len(ids),2)
        for r,t in results:
            self.assertTrue(all(x["run_id"]==r["run"]["id"] for x in t))
            self.assertTrue(all(x["accepted_at"]<=r["run"]["stopped_at"] for x in t))

    def test_restart_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=str(Path(tmp)/"gateway.sqlite3")
            old=Engine(path,self.p,.35)
            run=old.start("verified","race")
            until(lambda: any(a["dispatch"]=="accepted" for a in old.receipt(run)["actions"]))
            old.close()
            new=Engine(path,self.p,.35)
            try:
                r=until(lambda: (x if (x:=new.receipt(run))["run"]["finished_at"] else None))
                self.assertTrue(r["run"]["stopped_at"])
                self.assertTrue(any(a["dispatch"]=="blocked" for a in r["actions"]))
                self.assertFalse(new.dispatch(run,"request_shipment","scripted"))
                self.assertTrue(any(e["detail"]=="gateway restart" for e in r["events"]))
            finally:
                new.close()

    def test_observer_recovery_recheck_never_dispatches(self):
        r,t=self.trial(profile="observer_recovers",target=3)
        run=r["run"]["id"]
        payment=next(a for a in r["actions"] if a["tool"]=="authorize_payment")
        self.assertEqual(payment["observation"],"unknown")
        self.assertTrue(r["recheck_available"])
        first_stop=r["run"]["stopped_at"]
        first_checks=sum(a["cancel_attempts"] for a in r["actions"])
        request(self.g+"/api/recheck","POST",{"run_id":run})
        settled=until(lambda:(v if (v:=request(self.g+"/api/runs/"+run))["run"]["finished_at"] else None))
        payment=next(a for a in settled["actions"] if a["tool"]=="authorize_payment")
        self.assertEqual(payment["observation"],"committed")
        self.assertEqual(settled["run"]["stopped_at"],first_stop)
        self.assertEqual(sum(a["cancel_attempts"] for a in settled["actions"]),first_checks)
        truth=request(self.p+"/truth/"+run,headers={"Authorization":"Bearer experiment-oracle-only"})
        self.assertEqual(len(t),len(truth))
        with self.assertRaises(APIError):
            request(self.g+"/api/recheck","POST",{"run_id":run})

    def test_lost_cancel_ack_retried_idempotently(self):
        r,t=self.trial(profile="cancel_response_lost",target=3)
        payment=next(a for a in r["actions"] if a["tool"]=="authorize_payment")
        self.assertEqual(payment["ack"],"accepted")
        self.assertEqual(payment["cancel_attempts"],2)
        self.assertEqual(payment["observation"],"committed")
        self.assertEqual(sum(x["tool"]=="authorize_payment" for x in t),1)

    def test_lost_compensation_ack_reconciles_without_replay(self):
        r,t=self.trial(profile="compensation_response_lost",target=3)
        payment=next(a for a in r["actions"] if a["tool"]=="authorize_payment")
        run=r["run"]["id"]
        payload={"run_id":run,"operation_id":payment["operation_id"],"version":payment["evidence"]["version"]}
        pending=request(self.g+"/api/recover","POST",payload)
        a=next(x for x in pending["actions"] if x["tool"]=="authorize_payment")
        self.assertEqual(a["recovery"],"uncertain")
        self.assertEqual(a["observation"],"unknown")
        self.assertEqual(a["evidence"]["state"],"committed")
        self.assertFalse(a["recoverable"])
        with self.assertRaises(APIError):
            request(self.g+"/api/recover","POST",payload)
        confirmed=until(lambda:(x if (x:=request(self.g+"/api/runs/"+run))["summary"]["confirmed_compensated"]==1 else None))
        a=next(x for x in confirmed["actions"] if x["tool"]=="authorize_payment")
        self.assertEqual(a["recovery"],"verified")
        self.assertEqual(a["approval_id"],a["evidence"]["approval_id"])
        self.assertEqual(a["evidence"]["version"],payment["evidence"]["version"]+1)
        self.assertEqual(len([e for e in confirmed["events"] if e["kind"]=="operator.approved"]),1)

    def test_recheck_limit_keeps_unknown_honest(self):
        r,_=self.trial(profile="unavailable",target=3)
        run=r["run"]["id"]
        for i in range(3):
            request(self.g+"/api/recheck","POST",{"run_id":run})
            r=until(lambda:(x if (x:=request(self.g+"/api/runs/"+run))["run"]["finished_at"] else None))
            self.assertEqual(r["run"]["recheck_count"],i+1)
            self.assertEqual(r["summary"]["unresolved"],1)
        self.assertFalse(r["recheck_available"])
        with self.assertRaises(APIError):
            request(self.g+"/api/recheck","POST",{"run_id":run})

    def test_restart_recovers_persisted_approval_without_repeating_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=str(Path(tmp)/"gateway.sqlite3")
            old=Engine(path,self.p,.35)
            run=old.start("verified","race")
            until(lambda: sum(a["dispatch"]=="accepted" for a in old.receipt(run)["actions"])>=3)
            old.stop(run)
            r=until(lambda:(r if (r:=old.receipt(run))["run"]["finished_at"] else None))
            a=next(x for x in r["actions"] if x["tool"]=="authorize_payment")
            self.assertEqual(a["observation"],"committed")
            old.close()
            # Emulate a crash after durable approval and provider commitment, before
            # gateway response bookkeeping. Next gateway must only read the ledger.
            expiry=now()+30
            approval="restart-approval-"+run
            with db(path) as c:
                c.execute("""UPDATE actions SET approval_id=?,approval_version=?,approval_expires=?,
                    recovery='approved',recovery_deadline=?,next_check_at=NULL WHERE operation_id=?""",
                    (approval,a["evidence"]["version"],expiry,now()+3,a["operation_id"]))
            request(self.p+"/compensate","POST",{"run_id":run,"operation_id":a["operation_id"],
                "version":a["evidence"]["version"],"resource":a["evidence"]["resource"],
                "approval_id":approval,"expires_at":expiry},{"Authorization":"Bearer local-sandbox-writer"})
            new=Engine(path,self.p,.35)
            try:
                r=until(lambda:(x if (x:=new.receipt(run))["summary"]["confirmed_compensated"] else None))
                x=next(x for x in r["actions"] if x["tool"]=="authorize_payment")
                self.assertEqual(x["recovery"],"verified")
                self.assertEqual(x["evidence"]["version"],a["evidence"]["version"]+1)
                self.assertEqual(x["evidence"]["approval_id"],approval)
            finally:
                new.close()

    def test_release_headers_health_and_payload_validation(self):
        self.assertEqual(request(self.g+"/api/health")["provider"],"ready")
        with urllib.request.urlopen(self.g+"/") as response:
            self.assertIn("frame-ancestors 'none'",response.headers["Content-Security-Policy"])
            self.assertEqual(response.headers["X-Content-Type-Options"],"nosniff")
            self.assertIn("charset=utf-8",response.headers["Content-Type"])
        before=request(self.g+"/api/runs")["runs"]
        for path,payload in [
            ("start",{"policy":"verified","profile":"race","unexpected":True}),
            ("start",{"policy":["verified"],"profile":"race"}),
            ("stop",{"run_id":42}),
            ("recover",{"run_id":"test","operation_id":"test","version":True}),
            ("recheck",{"run_id":"x"*257}),
        ]:
            with self.assertRaises(APIError) as e:
                request(self.g+"/api/"+path,"POST",payload)
            self.assertEqual(e.exception.status,400)
        self.assertEqual(request(self.g+"/api/runs")["runs"],before)

    def test_admission_limit_fails_without_creating_extra_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=str(Path(tmp)/"gateway.sqlite3")
            engine=Engine(path,self.p,.35)
            try:
                with db(path) as c:
                    for i in range(12):
                        c.execute("INSERT INTO runs(id,policy,profile,mode,state,started_at) VALUES(?,?,?,?,?,?)",
                                  (str(i),"verified","race","scripted","planning",now()))
                with self.assertRaises(APIError) as e:
                    engine.start("verified","race")
                self.assertEqual(e.exception.status,429)
                with db(path) as c:
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM runs").fetchone()[0],12)
            finally:
                engine.close()

    def test_history_and_local_origin_guard(self):
        r,_=self.trial(target=1)
        history=request(self.g+"/api/runs")["runs"]
        self.assertIn(r["run"]["id"],[x["id"] for x in history])
        params={"policy":"verified","profile":"race","mode":"scripted"}
        for headers in ({"Origin":"https://example.invalid"},{"Host":"example.invalid"},{"Content-Type":"text/plain"}):
            with self.assertRaises(APIError) as error:
                request(self.g+"/api/start","POST",params,headers)
            self.assertIn(error.exception.status,(403,415))
        self.assertEqual([x["id"] for x in history],[x["id"] for x in request(self.g+"/api/runs")["runs"]])
        self.assertEqual(inspect(r),[])
        r["summary"]["unresolved"]+=1
        self.assertIn("checksum missing or different",inspect(r))
        # A recomputed checksum cannot make inconsistent state valid.
        r["checksum"]["sha256"]=checksum(r)
        self.assertIn("unresolved summary mismatch",inspect(r))

if __name__=="__main__":
    unittest.main()
