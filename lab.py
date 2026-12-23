"""Launch isolated real HTTP services for reproducible experiments."""
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from common import request

ROOT = Path(__file__).resolve().parent

def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

def until(fn, timeout=12, interval=.012):
    end = time.monotonic()+timeout
    while time.monotonic()<end:
        try:
            result = fn()
            if result:
                return result
        except Exception:
            pass
        time.sleep(interval)
    raise TimeoutError("condition did not occur")

@contextmanager
def lab(scale=.25, live=False):
    with tempfile.TemporaryDirectory() as tmp:
        env = os.environ.copy()
        if not live:
            env.pop("SENTRY_DSN", None)
        # Explicit independent oracle credential, never provided to gateway process.
        env["AFTERCALL_ORACLE_TOKEN"] = "experiment-oracle-only"
        pp, gp = port(), port()
        provider_url, gateway_url = f"http://127.0.0.1:{pp}", f"http://127.0.0.1:{gp}"
        p = subprocess.Popen([sys.executable, str(ROOT/"provider.py"), "--port", str(pp),
            "--db", str(Path(tmp)/"provider.sqlite3"), "--scale", str(scale)], env=env,
            stdout=subprocess.DEVNULL)
        g = None
        try:
            until(lambda: request(provider_url+"/health"))
            gateway_env = {k:v for k,v in env.items() if k!="AFTERCALL_ORACLE_TOKEN"}
            g = subprocess.Popen([sys.executable, str(ROOT/"app.py"), "--port", str(gp),
                "--db", str(Path(tmp)/"gateway.sqlite3"), "--provider", provider_url,
                "--scale", str(scale)], env=gateway_env, stdout=subprocess.DEVNULL)
            until(lambda: request(gateway_url+"/api/config"))
            yield gateway_url, provider_url
        finally:
            if g is not None and g.poll() is None and env.get("SENTRY_DSN"):
                try:
                    request(gateway_url+"/api/flush","POST",{},timeout=25)
                except Exception:
                    print("Sentry flush could not be confirmed; check remote ingestion.",flush=True)
            for proc in (g,p):
                if proc is not None:
                    proc.terminate()
                    proc.wait(timeout=10)

def run_trial(gateway, provider, policy, profile, admitted, mode="scripted"):
    run = request(gateway+"/api/start","POST",{"policy":policy,"profile":profile,"mode":mode})["run_id"]
    def read():
        return request(gateway+"/api/runs/"+run)
    end=time.monotonic()+(180 if mode=="live" else 12)
    while time.monotonic()<end:
        r=read()
        if r["run"]["error"]:
            raise RuntimeError(f"agent error in {run}: {r['run']['error']}")
        if sum(a["dispatch"] in ("intent","accepted","uncertain") for a in r["actions"])>=admitted:
            break
        time.sleep(.012)
    else:
        request(gateway+"/api/stop","POST",{"run_id":run})
        raise TimeoutError(f"admission target not reached in {run}")
    request(gateway+"/api/stop","POST",{"run_id":run})
    receipt = until(lambda: (r if (r:=read())["run"]["finished_at"] else None), timeout=30)
    truth = request(provider+"/truth/"+run, headers={"Authorization":"Bearer experiment-oracle-only"})
    return receipt, truth
