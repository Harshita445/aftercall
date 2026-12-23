"""Read-only remote ingestion verifier; requires an org-read Sentry token.

Official API references:
https://docs.sentry.io/api/explore/retrieve-an-organizations-ai-conversation/
https://docs.sentry.io/api/discover/retrieve-trace-metadata/
"""
import argparse
import getpass
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import quote
from common import APIError, request

def inspect_conversation(conversation, trace_id, usage, run_id=None):
    stats=conversation.get("stats") or {}
    spans=conversation.get("spans") or []
    ops={s.get("span.op") for s in spans if s.get("trace")==trace_id}
    expected=usage.get("total_tokens")
    matched_conversation=run_id is None or conversation.get("conversationId")==run_id
    split_matches=all(usage.get(local) is None or stats.get(remote)==usage[local]
                      for local,remote in (("prompt_tokens","inputTokens"),("completion_tokens","outputTokens")))
    return {"conversation_id":conversation.get("conversationId"),"trace_id":trace_id,
            "model_calls":stats.get("llmCalls"),"tool_calls":stats.get("toolCalls"),
            "input_tokens":stats.get("inputTokens"),"output_tokens":stats.get("outputTokens"),
            "total_tokens":stats.get("totalTokens"),"expected_total_tokens":expected,
            "tool_names":stats.get("toolNames"),"trace_span_ops":sorted(op for op in ops if op),
            "conversation_matches":matched_conversation,"token_split_matches":split_matches,
            "verified":bool(matched_conversation and split_matches and {"gen_ai.chat","gen_ai.execute_tool"}<=ops and
                isinstance(expected,int) and expected>0 and stats.get("totalTokens")==expected
                and (stats.get("llmCalls") or 0)>0 and (stats.get("toolCalls") or 0)>0)}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--org",required=True)
    p.add_argument("--project",required=True,help="Aftercall Sentry project slug")
    p.add_argument("--results",required=True,help="Live benchmark JSON")
    p.add_argument("--region",choices=("default","us","de"),default="default")
    p.add_argument("--attempts",type=int,default=3,help="Retry eventual-consistency misses")
    p.add_argument("--output",default="artifacts/private/sentry-verification.json")
    args=p.parse_args()
    input_data=json.loads(Path(args.results).read_text(encoding="utf-8-sig"))
    trials=list(input_data["trials"])
    trials.extend({**r,"policy":"verified"} for r in input_data.get("resilience",[]))
    if input_data.get("demo"):
        trials.append(input_data["demo"])
    if not trials or any(not re.fullmatch(r"[a-f0-9]{32}",row.get("trace_id") or "") for row in trials):
        raise SystemExit("Results lack actual SDK trace IDs; rerun with SENTRY_DSN configured.")
    token=os.getenv("SENTRY_AUTH_TOKEN") or getpass.getpass("Sentry org-read token (not saved): ")
    if not token:
        raise SystemExit("Authentication required")
    if not 1<=args.attempts<=10:
        p.error("--attempts must be 1 to 10")
    host={"default":"sentry.io","us":"us.sentry.io","de":"de.sentry.io"}[args.region]
    base="https://"+host+"/api/0/organizations/"+quote(args.org,safe="")+"/"
    auth={"Authorization":"Bearer "+token}
    results=[]
    for row in trials:
        trace=row["trace_id"]; run=row["run_id"]
        for attempt in range(args.attempts):
            try:
                conversation=request(base+"agents/conversations/"+quote(run,safe="")+"/?project="+quote(args.project,safe="")+"&statsPeriod=24h",
                                     headers=auth,timeout=15)
                item=inspect_conversation(conversation,trace,row["usage"],run_id=run)
                metadata=request(base+"trace-meta/"+trace+"/?statsPeriod=24h",headers=auth,timeout=15)
                item["remote_span_counts"]=metadata.get("spansCountMap")
                if row["policy"]=="verified":
                    counts=item["remote_span_counts"] or {}
                    item["verified"] = bool(item["verified"] and counts.get("aftercall.observe",0)>0 and counts.get("aftercall.stop",0)>0)
            except APIError as exc:
                item={"conversation_id":run,"trace_id":trace,"verified":False,"error_status":exc.status}
                if exc.status in (401,403):
                    raise SystemExit("Sentry API authorization failed; check the token and organization.") from None
            if item["verified"] or attempt==args.attempts-1:
                break
            time.sleep(5)
        results.append(item)
        print(run, "VERIFIED" if item["verified"] else "NOT VERIFIED",flush=True)
    path=Path(args.output);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps({"verified_runs":sum(r["verified"] for r in results),"runs":results},indent=2),encoding="utf-8")
    if not all(r["verified"] for r in results):
        raise SystemExit("One or more runs are not yet verified; inspect Sentry dashboard.")

if __name__=="__main__":
    main()
