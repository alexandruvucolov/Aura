# Custom RunPod serverless worker for Aura's NSFW pipeline (Juggernaut XL V9 + ReActor face swap).
# Models live on the attached network volume (see extra_model_paths.yaml).

FROM runpod/worker-comfyui:5.10.0-base

# Install the ReActor face-swap custom node
RUN comfy-node-install https://github.com/Gourieff/ComfyUI-ReActor.git

# ReActor runtime deps (onnxruntime-gpu + insightface are not in its requirements.txt)
RUN python -m pip install --no-cache-dir onnxruntime-gpu insightface onnx

# Disable ReActor's built-in NSFW content filter (return False immediately).
# Uses a path-agnostic search because comfy-node-install may place the node
# in a non-standard directory.
COPY patch_reactor.py /tmp/patch_reactor.py
RUN python /tmp/patch_reactor.py

# Point ComfyUI at the models on the attached network volume
COPY extra_model_paths.yaml /comfyui/extra_model_paths.yaml
