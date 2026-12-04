"""Patch ReActor: (1) disable the NSFW filter, (2) disable face-restore model auto-download.

The original reactor_sfw.py imports `transformers` at the top, which isn't installed.
We don't need the filter at all, so we overwrite the whole file.

We also disable ReActor's auto-download of face-restore models (GFPGAN, codeformer,
GPEN, ~1.3 GB). Our workflow sets ``face_restore_model="none"`` so these are never
used — but ReActor still downloads them on cold start, which is slow (~600 KB/s) and
times out ComfyUI's 30s queue request.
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

    # reactor_sfw.py lives at <ReActor>/scripts/reactor_sfw.py
    reactor_dir = f.parent.parent

    # (2) Patch get_restorers() so the face-restore dropdown never triggers downloads.
    nodes_py = reactor_dir / "nodes.py"
    if nodes_py.exists():
        with nodes_py.open("a") as nf:
            nf.write(
                '\n\n# --- Aura patch: skip face-restore model downloads ---\n'
                'def get_restorers():\n'
                '    return ["none"]\n'
            )
        print("patched get_restorers in:", nodes_py)
    else:
        print("WARNING: nodes.py not found at:", nodes_py)

    # (3) Belt-and-suspenders: make the module-level download a no-op.
    reactor_utils = reactor_dir / "reactor_utils.py"
    if reactor_utils.exists():
        with reactor_utils.open("a") as rf:
            rf.write(
                '\n\n# --- Aura patch: no-op download ---\n'
                'def download(*args, **kwargs):\n'
                '    return None\n'
            )
        print("patched download in:", reactor_utils)
    else:
        print("WARNING: reactor_utils.py not found at:", reactor_utils)

