"""One-command local dashboard; optional Sentry and isolated local Ollama."""
import argparse
import getpass
import importlib.util
import os
import secrets
import subprocess
import sys
import time
import webbrowser
from contextlib import nullcontext
from pathlib import Path
from urllib.parse import urlsplit
from common import request
from lab import until
from ollama_local import local_server

ROOT=Path(__file__).resolve().parent

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--local-ollama",action="store_true")
    p.add_argument("--model",default="qwen2.5:0.5b")
    p.add_argument("--sentry",action="store_true",help="Require SDK and prompt privately for DSN if absent")
    p.add_argument("--port",type=int,default=8765)
    p.add_argument("--provider-port",type=int,default=8766)
    p.add_argument("--open",action="store_true",help="Open dashboard in your browser")
    p.add_argument("--healthcheck",action="store_true",help="Check both services then exit")
    args=p.parse_args()
    env=os.environ.copy()
    if args.sentry:
        if not importlib.util.find_spec("sentry_sdk"):
            raise SystemExit("Install the SDK first: python -m pip install -r requirements.txt")
        env["SENTRY_DSN"]=env.get("SENTRY_DSN") or getpass.getpass("Sentry project DSN (not saved): ")
        parsed=urlsplit(env["SENTRY_DSN"])
        if parsed.scheme!="https" or not parsed.hostname or not parsed.username or not parsed.path.strip("/"):
            raise SystemExit("A valid HTTPS Sentry project DSN is required.")
    data=ROOT/"artifacts"/"private"
    data.mkdir(parents=True,exist_ok=True)
    for role in ("WRITER","OBSERVER","ORACLE"):
        env["AFTERCALL_"+role+"_TOKEN"]=secrets.token_urlsafe(32)
    with (local_server(args.model) if args.local_ollama else nullcontext(None)) as endpoint:
        if endpoint:
            env.update(AFTERCALL_MODEL=args.model,AFTERCALL_MODEL_PROVIDER="ollama",AFTERCALL_MODEL_URL=endpoint+"/api/chat")
        provider_url=f"http://127.0.0.1:{args.provider_port}"
        gateway_url=f"http://127.0.0.1:{args.port}"
        provider=gateway=None
        try:
            provider=subprocess.Popen([sys.executable,str(ROOT/"provider.py"),"--db",str(data/"provider.sqlite3"),
                 "--port",str(args.provider_port)],env=env,cwd=ROOT)
            until(lambda: request(provider_url+"/health"),timeout=15)
            if provider.poll() is not None:
                raise RuntimeError("Provider failed to start (possibly port already in use)")
            gateway_env={k:v for k,v in env.items() if k!="AFTERCALL_ORACLE_TOKEN"}
            gateway=subprocess.Popen([sys.executable,str(ROOT/"app.py"),"--db",str(data/"gateway.sqlite3"),
                 "--port",str(args.port),"--provider",provider_url],env=gateway_env,cwd=ROOT)
            config=until(lambda: request(gateway_url+"/api/config"),timeout=15)
            until(lambda: request(gateway_url+"/api/health"),timeout=15)
            if gateway.poll() is not None:
                raise RuntimeError("Gateway failed to start (possibly port already in use)")
            print("Aftercall dashboard:",gateway_url,flush=True)
            print("Model:",config.get("model_name") or "scripted only","| Sentry SDK configured:",config["sentry_configured"],flush=True)
            print("Sentry ingestion is not automatically verified.",flush=True)
            if args.open:
                webbrowser.open(gateway_url)
            if not args.healthcheck:
                print("Keep this terminal open; Ctrl+C stops the sandbox.",flush=True)
                while gateway.poll() is None and provider.poll() is None:
                    time.sleep(.5)
        except KeyboardInterrupt:
            pass
        finally:
            if gateway is not None and gateway.poll() is None and env.get("SENTRY_DSN"):
                try:
                    request(gateway_url+"/api/flush","POST",{},timeout=25)
                except Exception:
                    print("Sentry flush could not be confirmed. Verify remote trace ingestion.")
            for proc in (gateway,provider):
                if proc is not None and proc.poll() is None:
                    proc.terminate();proc.wait(timeout=10)

if __name__=="__main__":
    main()
