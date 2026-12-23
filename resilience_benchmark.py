"""Real HTTP resilience experiments with optional live local Ollama decisions."""
import argparse
import json
import os
from contextlib import nullcontext
from pathlib import Path
from common import request
from lab import lab, run_trial, until
from ollama_local import local_server

def payment(receipt):
    return next(a for a in receipt["actions"] if a["tool"]=="authorize_payment")

def trial(g,p,profile,mode):
    before,truth0=run_trial(g,p,"verified",profile,3,mode)
    run=before["run"]["id"]
    a=payment(before)
    intermediate=None
    if profile=="observer_recovers":
        assert a["observation"]=="unknown"
        intermediate=request(g+"/api/recheck","POST",{"run_id":run})
        after=until(lambda:(r if (r:=request(g+"/api/runs/"+run))["run"]["finished_at"] else None))
        passed=payment(after)["observation"]=="committed" and payment(after)["late_commit"] and before["run"]["stopped_at"]==after["run"]["stopped_at"]
    elif profile=="cancel_response_lost":
        after=before
        passed=a["cancel_attempts"]==2 and a["ack"]=="accepted" and a["observation"]=="committed"
    else:
        intermediate=request(g+"/api/recover","POST",{"run_id":run,"operation_id":a["operation_id"],"version":a["evidence"]["version"]})
        after=until(lambda:(r if (r:=request(g+"/api/runs/"+run))["summary"]["confirmed_compensated"]==1 else None))
        passed=payment(intermediate)["observation"]=="unknown" and payment(intermediate)["recovery"]=="uncertain" and payment(after)["recovery"]=="verified" and payment(after)["evidence"]["version"]==a["evidence"]["version"]+1
    truth1=request(p+"/truth/"+run,headers={"Authorization":"Bearer experiment-oracle-only"})
    passed=bool(passed and len(truth0)==len(truth1) and all(t["accepted_at"]<=before["run"]["stopped_at"] for t in truth1))
    return {"run_id":run,"profile":profile,"passed":passed,"model":before["run"]["model"],"usage":before["run"]["usage"],
        "initial_receipt":before,"intermediate_receipt":intermediate,"final_receipt":after,
        "oracle_before":truth0,"oracle_after":truth1}

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--model",default="qwen2.5:0.5b")
    parser.add_argument("--repeat",type=int,default=3)
    parser.add_argument("--output",default="resilience-results.json")
    args=parser.parse_args()
    records=[]
    with (local_server(args.model) if args.live else nullcontext(None)) as endpoint:
        if endpoint:
            os.environ.update(AFTERCALL_MODEL=args.model,AFTERCALL_MODEL_PROVIDER="ollama",AFTERCALL_MODEL_URL=endpoint+"/api/chat")
        with lab(.3,live=args.live) as (g,p):
            for _ in range(args.repeat):
                for profile in ("observer_recovers","cancel_response_lost","compensation_response_lost"):
                    record=trial(g,p,profile,"live" if args.live else "scripted")
                    records.append(record)
                    print(profile, "PASS" if record["passed"] else "FAIL",record["run_id"],flush=True)
                    Path(args.output).write_text(json.dumps({"kind":"live local inference with synthetic providers" if args.live else "scripted synthetic providers",
                        "passed":sum(r["passed"] for r in records),"runs":len(records),"records":records},indent=2),encoding="utf-8")
    if not all(r["passed"] for r in records):
        raise SystemExit("resilience experiment failed")
