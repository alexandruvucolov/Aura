# Custom RunPod serverless worker for Aura's NSFW pipeline (Juggernaut XL V9 + ReActor face swap).
# Models live on the attached network volume (see extra_model_paths.yaml).

FROM runpod/worker-comfyui:5.10.0-base

# libGL is required by opencv-python (pulled by ReActor/insightface); without it
# the worker crashes at startup with "libGL.so.1: cannot open shared object".
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*

# Install the ReActor face-swap custom node
RUN comfy-node-install https://github.com/Gourieff/ComfyUI-ReActor.git

# NOTE: do NOT `pip install insightface` here — it pulls opencv-python (GUI)
# and onnxruntime (CPU), which conflict with the base image and crash ComfyUI
# at startup. ReActor's install.py already installs onnxruntime-gpu, and the
# insightface models come from the network volume.

# Disable ReActor's built-in NSFW content filter (return False immediately).
# Uses a path-agnostic search because comfy-node-install may place the node
# in a non-standard directory.
COPY patch_reactor.py /tmp/patch_reactor.py
RUN python /tmp/patch_reactor.py

# Point ComfyUI at the models on the attached network volume
COPY extra_model_paths.yaml /comfyui/extra_model_paths.yaml
