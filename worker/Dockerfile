# Custom RunPod serverless worker for Aura's NSFW pipeline (Juggernaut XL V9 + ReActor face swap).
# Models live on the attached network volume (see extra_model_paths.yaml).

FROM runpod/worker-comfyui:5.10.0-base

# Pre-download ReActor's insightface models (buffalo_l face detection +
# inswapper_128 face swap) so the worker never downloads them at runtime.
# ReActor hardcodes these to /comfyui/models/insightface/ (it ignores
# extra_model_paths.yaml), and the runtime auto-download is throttled to a few
# KB/s on RunPod, which blocks the queue request until ComfyUI times out.
COPY download_models.py /tmp/download_models.py
RUN python /tmp/download_models.py

# ReActor needs torchvision (not in the base image). Match the base's cu128 torch.
RUN python -m pip install --no-cache-dir torchvision --index-url https://download.pytorch.org/whl/cu128

# Install the ReActor face-swap custom node
RUN comfy-node-install https://github.com/Gourieff/ComfyUI-ReActor.git

# Install ControlNet aux (OpenPose preprocessor) for pose-controlled generation
RUN comfy-node-install https://github.com/Fannovel16/comfyui_controlnet_aux.git

# Mirror ReActor's runtime deps into /opt/venv (the venv ComfyUI actually
# launches with). comfy-node-install puts them in /comfyui/.venv instead.
RUN python -m pip install --no-cache-dir onnxruntime-gpu onnx albumentations segment_anything ultralytics colour-science opencv-python-headless scipy einops scikit-image

# Replace ReActor's NSFW filter with a stub (also removes the transformers import)
COPY patch_reactor.py /tmp/patch_reactor.py
RUN python /tmp/patch_reactor.py

# Point ComfyUI at the models on the attached network volume
COPY extra_model_paths.yaml /comfyui/extra_model_paths.yaml

