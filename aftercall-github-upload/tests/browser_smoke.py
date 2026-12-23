"""Optional local Chromium UI test; output screenshot is for inspection only."""
import os
import argparse
import subprocess
import tempfile
from contextlib import nullcontext
from pathlib import Path
from lab import lab, port
from ollama_local import local_server

parser=argparse.ArgumentParser()
parser.add_argument("--live",action="store_true")
parser.add_argument("--model",default="qwen2.5:0.5b")
parser.add_argument("--profile",default="race")
parser.add_argument("--screenshot",type=Path)
args=parser.parse_args()
chrome = Path(os.getenv("AFTERCALL_CHROME", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"))
if not chrome.exists():
    raise SystemExit("Set AFTERCALL_CHROME to the Chromium executable")
with (local_server(args.model) if args.live else nullcontext(None)) as endpoint:
    if endpoint:
        os.environ.update(AFTERCALL_MODEL=args.model,AFTERCALL_MODEL_PROVIDER="ollama",AFTERCALL_MODEL_URL=endpoint+"/api/chat")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, lab(1,live=args.live) as (gateway, _):
        p=port()
        process=subprocess.Popen([str(chrome),"--headless=new","--use-angle=swiftshader","--enable-unsafe-swiftshader","--no-first-run",
            "--remote-debugging-port="+str(p),"--user-data-dir="+tmp,"--window-size=1440,1000","about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            shot=str(args.screenshot.resolve() if args.screenshot else Path(tmp)/"browser-smoke.png")
            subprocess.run(["node",str(Path(__file__).with_suffix(".js")),str(p),gateway,shot,
                            "live" if args.live else "scripted",args.profile],check=True,timeout=240 if args.live else 150)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
