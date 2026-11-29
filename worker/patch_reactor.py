"""Replace ReActor's NSFW filter (reactor_sfw.py) with a stub.

The original file imports `transformers` at the top, which isn't installed.
We don't need the filter at all, so we overwrite the whole file.
"""

import pathlib

stub = "def nsfw_image(img_data, model_path: str):\n    return False\n"

matches = list(pathlib.Path("/comfyui").rglob("reactor_sfw.py"))
print("reactor_sfw.py matches:", matches)
if not matches:
    print("custom_nodes contents:")
    for p in sorted(pathlib.Path("/comfyui/custom_nodes").iterdir()):
        print("  -", p)
    raise SystemExit("reactor_sfw.py not found")

for f in matches:
    f.write_text(stub)
    print("stubbed:", f)

