"""Pre-download ReActor's insightface models into the worker image.

ReActor hardcodes its model directory to ``/comfyui/models/insightface/`` (it
ignores ``extra_model_paths.yaml``), and its runtime auto-download of these
models is throttled to a few KB/s on RunPod — which blocks the whole queue
request until ComfyUI times out. Downloading them at build time (fast CI
network) bakes them in so the worker never has to download anything.
"""

from __future__ import annotations

import os
import shutil
import urllib.request
import zipfile

BASE_URL = "https://huggingface.co/datasets/Gourieff/ReActor/resolve/main/models"
INSIGHTFACE_DIR = "/comfyui/models/insightface"
BUFFALO_DIR = os.path.join(INSIGHTFACE_DIR, "models", "buffalo_l")


def _download(url: str, dest: str) -> None:
    print(f"Downloading {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "aura-worker-build"})
    with urllib.request.urlopen(req, timeout=1200) as resp, open(dest, "wb") as out:
        shutil.copyfileobj(resp, out, length=1024 * 1024)


def main() -> None:
    os.makedirs(BUFFALO_DIR, exist_ok=True)

    # buffalo_l (face detection / recognition) — a zip of several .onnx files.
    det_file = os.path.join(BUFFALO_DIR, "det_10g.onnx")
    if not os.path.exists(det_file):
        zip_path = "/tmp/buffalo_l.zip"
        _download(f"{BASE_URL}/buffalo_l.zip", zip_path)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(BUFFALO_DIR)
        # The archive may nest everything under a buffalo_l/ subfolder; flatten it.
        for root, _dirs, files in os.walk(BUFFALO_DIR):
            for name in files:
                if name.endswith(".onnx") and root != BUFFALO_DIR:
                    shutil.move(os.path.join(root, name), os.path.join(BUFFALO_DIR, name))
        os.remove(zip_path)

    # inswapper_128.onnx (the face-swap model) — a single large .onnx file.
    inswapper_path = os.path.join(INSIGHTFACE_DIR, "inswapper_128.onnx")
    if not os.path.exists(inswapper_path):
        _download(f"{BASE_URL}/inswapper_128.onnx", inswapper_path)

    print("buffalo_l files:", sorted(os.listdir(BUFFALO_DIR)))
    print("inswapper bytes:", os.path.getsize(inswapper_path))


if __name__ == "__main__":
    main()
