"""Writes down which settings the nodes of ComfyUI have that SpriteKiln uses. The Dockerfile runs this file by itself, so it only needs
Python's own library.

    python node_info.py <ComfyUI's folder> <file to write>
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

PORT = 8188


def flags(port: int, home: str | os.PathLike[str]) -> list[str]:
    """What ComfyUI always starts with. ``home``: a folder for what it needs only while it runs. Its own page isn't installed, and it
    has nothing to look for on the internet."""
    home = Path(home)
    for name in ("page", "user"):
        (home / name).mkdir(parents=True, exist_ok=True)
    return ["--listen", "127.0.0.1", "--port", str(port), "--front-end-root", str(home / "page"), "--user-directory", str(home / "user"),
            "--temp-directory", str(home), "--database-url", "sqlite:///:memory:", "--offline", "--disable-auto-launch"]


def used(comfyui: Path) -> set[str]:
    """The nodes in SpriteKiln's workflows."""
    files = (comfyui / "custom_nodes" / "spritekiln" / "workflows" / "api").glob("*.api.json")
    return {node["class_type"] for file in files for node in json.loads(file.read_text("utf-8")).values()}


def main() -> None:
    comfyui, target = Path(sys.argv[1]), Path(sys.argv[2])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        for name in ("input", "output"):
            (Path(home) / name).mkdir()
        command = [sys.executable, "main.py", "--cpu", *flags(PORT, home), "--input-directory", f"{home}/input", "--output-directory", f"{home}/output"]
        process = subprocess.Popen(command, cwd=comfyui)
        try:
            info = None
            for _ in range(600):
                if process.poll() is not None:
                    sys.exit("ComfyUI ended instead of starting: see above")
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/object_info", timeout=60) as answer:
                        info = json.load(answer)
                    break
                except (urllib.error.URLError, OSError):
                    time.sleep(1)
        finally:
            process.terminate()
            process.wait(30)
    if info is None:
        sys.exit("ComfyUI didn't start")
    needed = used(comfyui)
    if missing := sorted(needed - info.keys()):
        sys.exit(f"SpriteKiln uses nodes that aren't there: {', '.join(missing)}. See above why they couldn't be loaded")
    kept = {name: about for name, about in info.items() if name in needed or name.startswith("SK_") or name == "LoraLoaderModelOnly"}
    target.write_text(json.dumps(kept), "utf-8")
    print(f"{len(kept)} nodes written to {target}")


if __name__ == "__main__":
    main()
