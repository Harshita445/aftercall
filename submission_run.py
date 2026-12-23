"""One-command genuine cloud trace run; never claims remote verification from a flush.

Requires a user-owned Sentry project DSN. The workflow only sends synthetic
procurement prompts and telemetry, not actual payment/customer data.
"""
import argparse
import getpass
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from benchmark import analyse
from common import POLICIES, request
from lab import lab, run_trial, until
from ollama_local import local_server
from receipt_check import inspect
from resilience_benchmark import trial

def save(path, payload):
    temp=path.with_suffix(path.suffix+".tmp")
    temp.write_text(json.dumps(payload,indent=2),encoding="utf-8")
    temp.replace(path)

def require_dsn():
    raw=os.getenv("SENTRY_DSN") or getpass.getpass("Sentry project DSN (not saved): ")
    dsn=urlsplit(raw)
    if (dsn.scheme!="https" or not dsn.hostname or not dsn.username or not dsn.path.strip("/")
            or not (dsn.hostname=="sentry.io" or dsn.hostname.endswith(".sentry.io"))):
        raise SystemExit("Use the HTTPS DSN from your Sentry project. Local test DSNs are not accepted.")
    return raw

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",default="qwen2.5:0.5b")
    p.add_argument("--output-dir",type=Path,default=Path("artifacts/private/submission"))
    p.add_argument("--repeat",type=int,default=2)
    args=p.parse_args()
    os.environ["AFTERCALL_REQUIRED_ORDER"]="payment_first"
    os.environ["AFTERCALL_PROCUREMENT_TASK"]="The supplier must receive notification after the payment is authorized."
    if not 1<=args.repeat<=5:
        p.error("--repeat must be between 1 and 5")
    import sentry_sdk
    os.environ["SENTRY_DSN"]=require_dsn()
    out=args.output_dir.resolve()
    if out.exists() and any(out.iterdir()):
        raise SystemExit("Choose a new output directory; previous evidence will not be overwritten.")
    out.mkdir(parents=True,exist_ok=True)
    report={"kind":"real Ollama with Sentry SDK configured, synthetic procurement",
            "sdk_version":sentry_sdk.VERSION,"remote_ingestion_verified":False,
            "trials":[],"resilience":[],"demo":None}
    report_path=out/"results.json"

    def checkpoint():
        save(report_path,report)

    checkpoint()
    with local_server(args.model) as endpoint:
        os.environ.update(AFTERCALL_MODEL=args.model,AFTERCALL_MODEL_PROVIDER="ollama",
                          AFTERCALL_MODEL_URL=endpoint+"/api/chat")
        with lab(.4,live=True) as (g,provider):
            config=request(g+"/api/config")
            if not config.get("sentry_configured"):
                raise RuntimeError("Gateway SDK unavailable")
            for _ in range(args.repeat):
                for policy in POLICIES:
                    r,t=run_trial(g,provider,policy,"race",4,"live")
                    row=analyse(r,t,4)
                    assert not inspect(r), "Receipt invariants failed"
                    assert row["trace_id"] and row["usage"].get("total_tokens"), "Missing SDK trace or measured model tokens"
                    assert row["dispatch_after_stop"]==0 and row["false_confirmed_cancelled"]==0
                    report["trials"].append(row)
                    save(out/(row["run_id"]+".json"),{"receipt":r,"experiment_oracle":t})
                    checkpoint()
                    print(policy,row["run_id"],"trace",row["trace_id"],"tokens",row["usage"]["total_tokens"],flush=True)
            for profile in ("observer_recovers","cancel_response_lost","compensation_response_lost"):
                record=trial(g,provider,profile,"live")
                assert record["passed"],f"Resilience invariant failed: {profile}"
                trace=record["final_receipt"]["run"]["trace_id"]
                assert trace,"Missing correlation ID"
                report["resilience"].append({"profile":profile,"run_id":record["run_id"],"trace_id":trace,
                                             "passed":True,"usage":record["usage"]})
                save(out/(record["run_id"]+".json"),record)
                checkpoint()
                print(profile,record["run_id"],"trace",trace,flush=True)
            r,t=run_trial(g,provider,"verified","race",4,"live")
            pay=next(a for a in r["actions"] if a["tool"]=="authorize_payment")
            assert pay["late_commit"] and pay["recoverable"]
            request(g+"/api/recover","POST",{"run_id":r["run"]["id"],"operation_id":pay["operation_id"],"version":pay["evidence"]["version"]})
            final=until(lambda: x if (x:=request(g+"/api/runs/"+r["run"]["id"]))["summary"]["confirmed_compensated"] else None)
            report["demo"]={"run_id":r["run"]["id"],"trace_id":r["run"]["trace_id"],"policy":"verified",
                            "usage":r["run"]["usage"],"verified_compensation":True}
            save(out/(r["run"]["id"]+".json"),{"receipt_before":r,"receipt_after":final,"oracle_before":t,
                "oracle_after":request(provider+"/truth/"+r["run"]["id"],headers={"Authorization":"Bearer experiment-oracle-only"})})
            request(g+"/api/flush","POST",{},timeout=25)
            report["flush_requested"]=True
            checkpoint()
    print("Captured local receipts and requested SDK flush. Verify remote Sentry ingestion separately.")
    print("Results:",report_path)
    print("Use verify_sentry.py with the actual organization/project and read-only token.")

if __name__=="__main__":
    main()
