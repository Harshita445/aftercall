"""Isolated, no-download Ollama harness using existing local model files.

The original Ollama store is read-only here. The selected model's blobs are
copied into a temporary store to let Ollama migrate its own metadata safely.
"""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from common import request
from lab import port, until

@contextmanager
def local_server(model="qwen2.5:0.5b", source=None):
    if not shutil.which("ollama"):
        raise RuntimeError("Ollama is not installed")
    source = Path(source or os.environ.get("OLLAMA_MODELS") or Path.home()/".ollama"/"models")
    name, tag = model.rsplit(":", 1) if ":" in model else (model, "latest")
    # Deliberately require a local standard-library model; never pull a model automatically.
    if not name.replace(".", "").replace("-", "").isalnum() or not tag.replace(".", "").replace("-", "").isalnum():
        raise ValueError("invalid local model name or tag")
    relative = Path("manifests")/"registry.ollama.ai"/"library"/name/tag
    manifest_file = source/relative
    if not manifest_file.is_file():
        raise RuntimeError(f"local Ollama model manifest missing: {model}")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="aftercall-ollama-", ignore_cleanup_errors=True) as directory:
        root = Path(directory)
        dest = root/"models"
        (dest/relative).parent.mkdir(parents=True)
        shutil.copy2(manifest_file, dest/relative)
        (dest/"blobs").mkdir()
        for layer in [manifest["config"], *manifest["layers"]]:
            digest = layer["digest"]
            if not digest.startswith("sha256:") or len(digest)!=71 or not all(x in "0123456789abcdef" for x in digest[7:]):
                raise ValueError("invalid model blob digest")
            filename = digest.replace(":", "-")
            if not (dest/"blobs"/filename).exists():
                shutil.copyfile(source/"blobs"/filename, dest/"blobs"/filename)
        endpoint = f"http://127.0.0.1:{port()}"
        env = {**os.environ, "OLLAMA_MODELS":str(dest), "OLLAMA_HOST":endpoint,
            "OLLAMA_NO_CLOUD":"true", "OLLAMA_NOPRUNE":"true", "OLLAMA_VULKAN":"false",
            "OLLAMA_CONTEXT_LENGTH":"1024", "OLLAMA_NUM_PARALLEL":"1", "OLLAMA_KEEP_ALIVE":"0"}
        with (root/"ollama.log").open("w", encoding="utf-8") as log:
            p = subprocess.Popen(["ollama","serve"], env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                tags = until(lambda: request(endpoint+"/api/tags", timeout=1), timeout=60, interval=.5)
                if not any(m["name"]==model for m in tags["models"]):
                    raise RuntimeError("temporary Ollama model not loaded into registry")
                yield endpoint
            finally:
                p.terminate()
                p.wait(timeout=10)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--model",default="qwen2.5:0.5b")
    args=parser.parse_args()
    with local_server(args.model) as url:
        print("Local model endpoint:",url,flush=True)
        input("Press Enter to stop the isolated Ollama server.\n")
