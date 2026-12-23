"""Record a captioned MP4 of the genuine browser demo (no remote trace claims)."""
import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path
from lab import lab, port
from ollama_local import local_server

ROOT=Path(__file__).resolve().parent

def stamp(seconds):
    millis=round(seconds*1000)
    minutes,ms=divmod(millis,60_000)
    hours,minute=divmod(minutes,60)
    sec,ms=divmod(ms,1000)
    return f"{hours:02}:{minute:02}:{sec:02},{ms:03}"

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",default="qwen2.5:0.5b")
    p.add_argument("--output",type=Path,default=ROOT/"artifacts"/"Aftercall-demo.mp4")
    args=p.parse_args()
    os.environ["AFTERCALL_REQUIRED_ORDER"]="payment_first"
    os.environ["AFTERCALL_PROCUREMENT_TASK"]="The supplier must receive notification after the payment is authorized."
    output=args.output.resolve()
    output.parent.mkdir(parents=True,exist_ok=True)
    if output.exists():
        raise SystemExit("Output already exists; choose another filename")
    from imageio_ffmpeg import get_ffmpeg_exe
    chrome=Path(os.getenv("AFTERCALL_CHROME",r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"))
    if not chrome.exists():
        raise SystemExit("Set AFTERCALL_CHROME to Chromium executable")
    # Local recording: prevents accidentally transmitting synthetic demo data.
    os.environ.pop("SENTRY_DSN",None)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d, local_server(args.model) as endpoint:
        root=Path(d)
        os.environ.update(AFTERCALL_MODEL=args.model,AFTERCALL_MODEL_PROVIDER="ollama",AFTERCALL_MODEL_URL=endpoint+"/api/chat")
        with lab(1,live=True) as (g,_):
            debug_port=port()
            proc=subprocess.Popen([str(chrome),"--headless=new","--use-angle=swiftshader","--enable-unsafe-swiftshader","--no-first-run",
                "--remote-debugging-port="+str(debug_port),"--user-data-dir="+str(root/"profile"),
                "--window-size=1440,900","about:blank"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                subprocess.run(["node",str(ROOT/"record_demo.js"),str(debug_port),g,str(root)],check=True,timeout=300)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=10)
        data=json.loads((root/"recording.json").read_text(encoding="utf-8"))
        (root/"captions.srt").write_text("\n\n".join(f"{i+1}\n{stamp(m['start'])} --> {stamp(m['end'])}\n{m['text']}" for i,m in enumerate(data["marks"]))+"\n",encoding="utf-8")
        subprocess.run([get_ffmpeg_exe(),"-hide_banner","-loglevel","error","-n","-framerate","2","-i",
            "frame-%05d.jpg","-vf","pad=iw:ih+88:0:0:color=0x202421,subtitles=captions.srt:force_style='Fontname=Segoe UI,Fontsize=9,PrimaryColour=&H00FFFFFF,Outline=0,Shadow=0,MarginV=9'",
            "-r","24","-c:v","libx264","-preset","fast","-crf","20","-pix_fmt","yuv420p","-movflags","+faststart",str(output)],cwd=root,check=True,timeout=150)
        output.with_suffix(".json").write_text(json.dumps(data,indent=2),encoding="utf-8")
        print("Recorded local demo:",output,"duration",data["seconds"],"seconds")

if __name__=="__main__":
    main()
