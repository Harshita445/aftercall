"""Export real sandbox evidence from an isolated run; never sends a real payment."""
import json
import argparse
import os
from contextlib import nullcontext
from pathlib import Path
from common import request
from lab import lab, run_trial
from ollama_local import local_server

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--model",default="qwen2.5:0.5b")
    args=parser.parse_args()
    with (local_server(args.model) if args.live else nullcontext(None)) as endpoint:
      if endpoint:
        os.environ.update(AFTERCALL_MODEL=args.model,AFTERCALL_MODEL_PROVIDER="ollama",AFTERCALL_MODEL_URL=endpoint+"/api/chat")
      with lab(.4,live=args.live) as (g,p):
        r,t=run_trial(g,p,"verified","race",4,"live" if args.live else "scripted")
        a=next(a for a in r["actions"] if a["tool"]=="authorize_payment")
        assert a["late_commit"] and a["ack"]=="accepted" and a["recoverable"]
        recovered=request(g+"/api/recover","POST",{"run_id":r["run"]["id"],"operation_id":a["operation_id"],
                                                   "version":a["evidence"]["version"]})
        assert recovered["summary"]["confirmed_compensated"]==1
        final_truth=request(p+"/truth/"+r["run"]["id"],headers={"Authorization":"Bearer experiment-oracle-only"})
        result={"kind":"real local Ollama with synthetic provider" if args.live else "scripted synthetic provider experiment","before_recovery":r,"after_recovery":recovered,
                "experiment_oracle_before":t,"experiment_oracle_after":final_truth}
        Path("live-demo-evidence.json" if args.live else "demo-evidence.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
        print("Verified sandbox compensation:",r["run"]["id"])

if __name__=="__main__":
    main()
