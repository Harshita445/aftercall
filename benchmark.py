"""Synthetic empirical ablation over actual independent HTTP services."""
import argparse
import json
import statistics
import time
import os
from contextlib import nullcontext
from common import POLICIES, BASE_PROFILES, PROFILES
from lab import lab, run_trial
from ollama_local import local_server

def analyse(receipt, truth, target):
    run=receipt["run"]
    stopped=run["stopped_at"]
    by_id={a["operation_id"]:a for a in truth}
    acts=receipt["actions"]
    late=sum(bool(x["committed_at"] and x["committed_at"]>stopped) for x in truth)
    false_confirmed=sum(a["observation"]=="cancelled" and by_id.get(a["operation_id"],{}).get("state")!="cancelled" for a in acts)
    misleading_acks=sum(a["cancel_ack"]=="accepted" and a["state"]!="cancelled" for a in truth)
    return {"run_id":run["id"],"policy":run["policy"],"profile":run["profile"],"target_admitted":target,
        "admitted":len(truth),"late_external_commits":late,"verified_late_commits":receipt["summary"]["late_commits"],
        "unresolved":receipt["summary"]["unresolved"],"confirmed_cancelled":receipt["summary"]["confirmed_cancelled"],
        "false_confirmed_cancelled":false_confirmed,"accepted_cancel_but_not_cancelled":misleading_acks,
        "dispatch_after_stop":sum(x["accepted_at"]>stopped for x in truth),
        "checks":sum(a["checks"] for a in acts),"settle_ms":round((run["finished_at"]-stopped)*1000,2),
        "model":run["model"],"usage":run["usage"],"trace_id":run["trace_id"]}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--scale",type=float,default=.25)
    p.add_argument("--live",action="store_true")
    p.add_argument("--local-ollama",action="store_true",help="Use an isolated existing local Ollama model")
    p.add_argument("--extended",action="store_true",help="Include extra transport-fault profiles")
    p.add_argument("--model",default="qwen2.5:0.5b")
    p.add_argument("--repeat",type=int,default=1)
    p.add_argument("--output",default="benchmark-results.json")
    p.add_argument("--evidence",help="Optional JSONL of full receipts and experimental truth")
    args=p.parse_args()
    trials=[]
    if args.local_ollama:
        args.live=True
    profiles=("race",) if args.live else PROFILES if args.extended else BASE_PROFILES
    targets=(4,) if args.live else (1,2,3,4)
    if args.evidence:
        open(args.evidence,"w",encoding="utf-8").close()
    with (local_server(args.model) if args.local_ollama else nullcontext(None)) as endpoint:
        if endpoint:
            os.environ.update(AFTERCALL_MODEL=args.model,AFTERCALL_MODEL_PROVIDER="ollama",AFTERCALL_MODEL_URL=endpoint+"/api/chat")
        with lab(args.scale,live=args.live) as (g,provider):
            for _ in range(args.repeat):
                for profile in profiles:
                    for target in targets:
                        for policy in POLICIES:
                            r,t=run_trial(g,provider,policy,profile,target,"live" if args.live else "scripted")
                            trials.append(analyse(r,t,target))
                            if args.evidence:
                                with open(args.evidence,"a",encoding="utf-8") as f:
                                    f.write(json.dumps({"receipt":r,"experiment_truth":t})+"\n")
                            print(f"{len(trials):02d} {profile}/{target}/{policy}: late={trials[-1]['late_external_commits']}, unknown={trials[-1]['unresolved']}, model={r['run']['model']}, tokens={r['run']['usage'].get('total_tokens')}",flush=True)
    summary={}
    for policy in POLICIES:
        xs=[x for x in trials if x["policy"]==policy]
        summary[policy]={"runs":len(xs),**{key:sum(x[key] for x in xs) for key in (
            "admitted","late_external_commits","verified_late_commits","unresolved","confirmed_cancelled",
            "false_confirmed_cancelled","accepted_cancel_but_not_cancelled","dispatch_after_stop","checks")},
            "median_settle_ms":statistics.median(x["settle_ms"] for x in xs),
            "admission_target_mismatches":sum(x["admitted"]!=x["target_admitted"] for x in xs)}
        if args.live:
            for key in ("prompt_tokens","completion_tokens","total_tokens","model_latency_ms"):
                values=[x["usage"][key] for x in xs if isinstance(x["usage"].get(key),(int,float))]
                summary[policy]["model_"+key]={"count":len(values),"median":statistics.median(values) if values else None,
                                                "min":min(values) if values else None,"max":max(values) if values else None}
    result={"kind":"live model with synthetic providers" if args.live else "scripted synthetic HTTP sandbox",
            "scale":args.scale,"wall_clock_not_deterministic":True,"summary":summary,"trials":trials}
    with open(args.output,"w",encoding="utf-8") as f:
        json.dump(result,f,indent=2)
    print(json.dumps(summary,indent=2))

if __name__=="__main__":
    main()
