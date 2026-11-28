"""Disable ReActor's built-in NSFW content filter at build time.

The filter lives in ``reactor_sfw.py``. Its path varies depending on how
``comfy-node-install`` placed the node, so we locate it dynamically and make
``nsfw_image`` return False immediately (never block).
"""

import pathlib

matches = list(pathlib.Path("/comfyui").rglob("reactor_sfw.py"))
print("reactor_sfw.py matches:", matches)

if not matches:
    print("custom_nodes contents:")
    for p in sorted(pathlib.Path("/comfyui/custom_nodes").iterdir()):
        print("  -", p)
    raise SystemExit("reactor_sfw.py not found")

for f in matches:
    lines = f.read_text().splitlines()
    if any(line.strip() == "return False" for line in lines[:10]):
        print("already patched:", f)
        continue
    out = []
    for line in lines:
        out.append(line)
        if line.startswith("def nsfw_image"):
            out.append("    return False")
    f.write_text("\n".join(out) + "\n")
    print("patched:", f)
