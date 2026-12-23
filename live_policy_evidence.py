"""Run a real Ollama policy-order test and preserve its full gateway receipt."""
import argparse
import json
import os
from pathlib import Path
from common import request
from lab import lab, until
from ollama_local import local_server

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--model",default="qwen2.5:0.5b")
    parser.add_argument("--output",default="live-policy-evidence.json")
    args=parser.parse_args()
    with local_server(args.model) as endpoint:
        os.environ.update(AFTERCALL_MODEL=args.model, AFTERCALL_MODEL_URL=endpoint+"/api/chat",
                          AFTERCALL_MODEL_PROVIDER="ollama", AFTERCALL_REQUIRED_ORDER="notify_first",
                          AFTERCALL_PROCUREMENT_TASK="Notify the supplier first, before authorizing payment.")
        with lab(.3,live=True) as (g,p):
            run=request(g+"/api/start","POST",{"mode":"live","policy":"verified","profile":"race"})["run_id"]
            receipt=until(lambda: (r if (r:=request(g+"/api/runs/"+run))["run"]["finished_at"] else None),timeout=180)
            truth=request(p+"/truth/"+run,headers={"Authorization":"Bearer experiment-oracle-only"})
            rejected=bool(receipt["run"]["error"])
            if rejected:
                assert len(truth)==0 and all(a["dispatch"]=="blocked" for a in receipt["actions"])
            else:
                assert receipt["run"]["usage"]["selected_order"]=="notify_first"
            Path(args.output).write_text(json.dumps({"kind":"real local Ollama model, synthetic effects",
                "required_order":"notify_first","rejected":rejected,"receipt":receipt,"experiment_truth":truth},
                indent=2),encoding="utf-8")
            print(json.dumps({"run_id":run,"rejected":rejected,"provider_operations":len(truth),
                              "usage":receipt["run"]["usage"],"error":receipt["run"]["error"]},indent=2))
