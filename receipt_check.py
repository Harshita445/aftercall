"""Portable receipt consistency and checksum check (not a provider signature)."""
import argparse
import hashlib
import json
from pathlib import Path

TERMINAL={"cancelled","committed","compensated"}

def checksum(receipt):
    body={k:v for k,v in receipt.items() if k!="checksum"}
    return hashlib.sha256(json.dumps(body,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def inspect(receipt):
    issues=[]
    if receipt.get("checksum",{}).get("sha256")!=checksum(receipt):
        issues.append("checksum missing or different")
    run=receipt["run"]
    actions=receipt["actions"]
    if len({a["operation_id"] for a in actions})!=len(actions):
        issues.append("duplicate operation ID")
    for a in actions:
        e=a.get("evidence")
        if a["run_id"]!=run["id"] or a["operation_id"]!=f"{run['id']}:{a['tool']}":
            issues.append("operation scope mismatch")
        if a["dispatch"]=="blocked" and a.get("sent_at") is not None:
            issues.append("blocked operation has dispatch intent")
        if run["stopped_at"] and a.get("sent_at") and a["sent_at"]>run["stopped_at"]:
            issues.append("new dispatch intent after barrier")
        if a["observation"] in TERMINAL and (not e or e["state"]!=a["observation"] or e["operation_id"]!=a["operation_id"]):
            issues.append("terminal status lacks matching evidence")
        if a.get("recovery")=="verified" and (not e or e["state"]!="compensated" or e["approval_id"]!=a["approval_id"]):
            issues.append("verified recovery lacks matching approval")
    expected=sum(a["dispatch"] in ("intent","accepted","uncertain") and a["observation"] not in TERMINAL for a in actions)
    if expected!=receipt["summary"]["unresolved"]:
        issues.append("unresolved summary mismatch")
    return issues

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("receipt")
    args=p.parse_args()
    data=json.loads(Path(args.receipt).read_text(encoding="utf-8"))
    issues=inspect(data)
    print(json.dumps({"consistent":not issues,"issues":issues,
        "limitation":"Checksum detects changes relative to a trusted original; it is not a signature or independent provider proof."},indent=2))
    raise SystemExit(1 if issues else 0)
