"""Capture actual Sentry SDK HTTP envelopes on loopback. NOT remote ingestion.

This harness exists to test the serialization/trace correlation contract before
sending synthetic demo data to the entrant's real Sentry project.
"""
import argparse
import gzip
import json
import os
import threading
from datetime import datetime
from contextlib import contextmanager
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from common import request
from lab import lab, run_trial, until
from ollama_local import local_server
from receipt_check import inspect

@contextmanager
def envelope_receiver(events):
    from sentry_sdk.envelope import Envelope

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                if self.path.split("?")[0] != "/api/1/envelope/":
                    self.send_error(404)
                    return
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 < n <= 4_000_000:
                    self.send_error(413)
                    return
                body = self.rfile.read(n)
                if self.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                envelope = Envelope.deserialize(body)
                for item in envelope.items:
                    if item.type in ("transaction","span"):
                        event=json.loads(item.get_bytes())
                        if item.type=="span":
                            event["_envelope_item_type"]="span"
                        events.append(event)
                    elif item.type not in ("client_report",):
                        print("SDK envelope item:",item.type,flush=True)
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()
            except Exception as exc:
                print("SDK receiver rejected envelope:", type(exc).__name__, flush=True)
                self.send_error(400)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://aftercall-local-test@127.0.0.1:{server.server_port}/1"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()

def inspect_transport(events, receipt):
    run = receipt["run"]
    trace_id = run.get("trace_id")
    if not trace_id:
        raise AssertionError("SDK did not assign a trace ID")
    spans = []
    for event in events:
        if event.get("_envelope_item_type") == "span":
            # SDK 2.78 emits gen_ai spans as typed standalone span batches.
            # Older SDK versions may put them inside a transaction event instead.
            for item in event.get("items", []):
                if item.get("trace_id") != trace_id:
                    continue
                attrs = {key: value.get("value") if isinstance(value,dict) and "value" in value else value
                         for key,value in (item.get("attributes") or {}).items()}
                spans.append({"op":attrs.get("sentry.op"),"span_id":item.get("span_id"),
                              "parent_span_id":item.get("parent_span_id"),"data":attrs,
                              "service":attrs.get("server.address"),
                              "start":item.get("start_timestamp"),"end":item.get("end_timestamp")})
            continue
        tx = event.get("contexts", {}).get("trace", {})
        if tx.get("trace_id") != trace_id:
            continue
        spans.append({"op": tx.get("op"), "span_id": tx.get("span_id"),
                      "parent_span_id": tx.get("parent_span_id"), "data": tx.get("data") or {},
                      "service":event.get("server_name"),"start":event.get("start_timestamp"),"end":event.get("timestamp")})
        for span in event.get("spans", []):
            if span.get("trace_id") == trace_id:
                spans.append({"op": span.get("op"), "span_id": span.get("span_id"),
                              "parent_span_id": span.get("parent_span_id"), "data": span.get("data") or {},
                              "service":event.get("server_name"),"start":span.get("start_timestamp"),"end":span.get("timestamp")})
    ops = {span["op"] for span in spans}
    expected = {"gen_ai.invoke_agent", "gen_ai.chat", "gen_ai.execute_tool", "aftercall.stop", "aftercall.cancel",
                "aftercall.observe", "aftercall.provider.http", "aftercall.provider.commit", "aftercall.compensate"}
    missing = expected - ops
    if missing:
        raise AssertionError(f"Expected same-trace operations missing: {sorted(missing)}; saw {sorted(ops)}")
    chats = [s for s in spans if s["op"] == "gen_ai.chat"]
    assert len(chats) == 1, "Expected one observed native model request"
    usage = run["usage"]
    chat = chats[0]["data"]
    for source, target in (("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens"), ("total_tokens", "total_tokens")):
        assert chat.get("gen_ai.usage." + target) == usage[source], f"Token mismatch: {source}"
    assert chat.get("gen_ai.conversation.id") == run["id"], "Conversation ID missing"
    assert {"aftercall-gateway", "aftercall-provider"} <= {s["service"] for s in spans}
    ids = {s["span_id"] for s in spans}
    linked = [s for s in spans if s["parent_span_id"] in ids]
    assert any(s["service"] == "aftercall-provider" for s in linked), "Provider trace not linked"
    # Only retain fields needed for debugging; full SDK envelopes may contain metadata.
    def as_epoch(value):
        if isinstance(value,(float,int)):
            return float(value)
        if isinstance(value,str):
            return datetime.fromisoformat(value.replace("Z","+00:00")).timestamp()
        return None
    summary=[]
    for s in spans:
        start,end=as_epoch(s.get("start")),as_epoch(s.get("end"))
        summary.append({"op":s["op"],"span_id":s["span_id"],"parent_span_id":s["parent_span_id"],
                        "service":s["service"],"start_epoch":start,"end_epoch":end,
                        "duration_ms":round((end-start)*1000,3) if start is not None and end is not None else None,
                        "operation_id":s["data"].get("aftercall.operation_id")})
    summary.sort(key=lambda s:s["start_epoch"] or 0)
    return {"trace_id":trace_id,"run_id":run["id"],"verified_local_transport":True,
            "remote_ingestion_verified":False,"expected_operations":sorted(expected),
            "captured_spans":len(spans),"linked_spans":len(linked),"model_usage":usage,
            "model_span_tokens":{k:chat.get("gen_ai.usage."+k) for k in ("input_tokens","output_tokens","total_tokens")},
            "spans":summary}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", default="qwen2.5:0.5b")
    p.add_argument("--output", default="sdk-local-transport-evidence.json")

    args = p.parse_args()
    os.environ["AFTERCALL_REQUIRED_ORDER"]="payment_first"
    os.environ["AFTERCALL_PROCUREMENT_TASK"]="The supplier must receive notification after the payment is authorized."
    output=Path(args.output)
    if output.exists():
        raise SystemExit("Output already exists. Choose a new file to preserve evidence.")
    events=[]
    with envelope_receiver(events) as dsn, local_server(args.model) as endpoint:
        # The fake DSN points solely to an actual loopback HTTP receiver.
        os.environ.update(SENTRY_DSN=dsn, AFTERCALL_MODEL=args.model, AFTERCALL_MODEL_PROVIDER="ollama",
                          AFTERCALL_MODEL_URL=endpoint+"/api/chat")
        with lab(.4, live=True) as (g, provider):
            r, t = run_trial(g, provider, "verified", "race", 4, "live")
            payment = next(a for a in r["actions"] if a["tool"] == "authorize_payment")
            assert payment["late_commit"] and payment["recoverable"], "Expected late payment"
            final = request(g+"/api/recover", "POST", {"run_id":r["run"]["id"],
                "operation_id":payment["operation_id"],"version":payment["evidence"]["version"]})
            final = until(lambda: x if (x:=request(g+"/api/runs/"+r["run"]["id"]))["summary"]["confirmed_compensated"] else None)
            assert not inspect(final), "Invalid final receipt"
            truth = request(provider+"/truth/"+r["run"]["id"], headers={"Authorization":"Bearer experiment-oracle-only"})
            request(g+"/api/flush", "POST", {}, timeout=25)
        result=inspect_transport(events, final)
        result.update({"kind":"actual Sentry SDK loopback transport + actual Ollama model + synthetic provider",
                       "receipt_before":r,"receipt_after":final,"oracle_before":t,"oracle_after":truth})
        output.write_text(json.dumps(result,indent=2),encoding="utf-8")
        print(json.dumps({k:v for k,v in result.items() if k not in ("spans","receipt_before","receipt_after","oracle_before","oracle_after")},indent=2))

if __name__ == "__main__":
    main()
