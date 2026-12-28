"""Exports a game, or takes a picture of it. The argument is a folder with request.json and game.tar; answer.json and result are added.

    {"op": "export", "platform": "web", "name": "my-game", "presets": "..."}    the result is a ZIP
    {"op": "picture", "seconds": 3}                                             the result is a PNG"""

import json
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

GODOT = os.environ.get("GODOT", "/opt/godot/godot")
TEMPLATES = Path("/opt/godot/templates")  # without it: those of whoever runs this
PLATFORMS = {"web": ("Web", "index.html"), "windows": ("Windows Desktop", "{name}.exe"), "linux": ("Linux", "{name}.x86_64"), "macos": ("macOS", "{name}.zip")}
LOG = 200_000  # bytes of what Godot says
COLOURS = re.compile(r"\x1b\[[0-9;]*m")
FPS = 20


class Problem(Exception):
    def __init__(self, message: str, log: str = ""):
        super().__init__(message)
        self.log = log


def unpack(file: Path, project: Path) -> None:
    project.mkdir()
    with tarfile.open(file) as tar:
        for member in tar:
            try:
                tar.extract(member, project, filter="data")
            except tarfile.FilterError:
                pass  # a link that leads out of the game


def run(folder: Path, *command: str, seconds: float) -> tuple[int, str]:
    """The exit code, and what it said."""
    home = folder / "home"
    templates = home / ".local/share/godot/export_templates"
    if not templates.exists() and TEMPLATES.exists():
        templates.mkdir(parents=True)
        (templates / (TEMPLATES / "version.txt").read_text("utf-8").strip()).symlink_to(TEMPLATES)
    if not TEMPLATES.exists() and not templates.exists():
        templates.parent.mkdir(parents=True)
        templates.symlink_to(Path.home() / ".local/share/godot/export_templates")
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home), "TMPDIR": str(folder), "LANG": "C.UTF-8", "LIBGL_ALWAYS_SOFTWARE": "1"}
    home.mkdir(exist_ok=True)
    log = folder / "log.txt"
    with open(log, "wb") as out:
        try:
            code = subprocess.run(command, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=seconds).returncode
        except subprocess.TimeoutExpired:
            code = -1
    data = log.read_bytes()
    text = data if len(data) <= LOG else data[:LOG // 2] + b"\n[...]\n" + data[-LOG // 2:]
    said = COLOURS.sub("", text.decode("utf-8", "replace"))
    return code, said + (f"\nIt took longer than {seconds:g} seconds and was stopped.\n" if code == -1 else "")


def errors(log: str) -> str:
    """The lines that say what is wrong, with where that is."""
    lines, found = log.splitlines(), []
    for i, line in enumerate(lines):
        if re.match(r"\s*(SCRIPT ERROR|ERROR|USER ERROR|Parse Error)\b", line):
            found.append(line.strip())
            if i + 1 < len(lines) and lines[i + 1].lstrip().startswith(("at:", "GDScript::", "res://")):
                found.append("   " + lines[i + 1].strip())
    return "\n".join(dict.fromkeys(found))


def preset_for(project: Path, platform: str, usual: str) -> str:
    """The name of the preset for a platform: the game's own, or the usual one, which is added."""
    file = project / "export_presets.cfg"
    text = file.read_text("utf-8", "replace") if file.is_file() and not file.is_symlink() else ""
    # Threads need a web server with special settings, and extensions other templates.
    text = re.sub(r"(?m)^variant/(thread|extensions)_support\s*=.*$", r"variant/\1_support=false", text)
    for section in re.split(r"(?m)^(?=\[preset\.\d+\]\s*$)", text):
        if re.search(rf'(?m)^platform\s*=\s*"{re.escape(platform)}"', section) and (name := re.search(r'(?m)^name\s*=\s*"([^"\\]+)"', section)):
            break
    else:
        number = len(re.findall(r"(?m)^\[preset\.\d+\]\s*$", text))
        sections = re.split(r"(?m)^(?=\[preset\.\d+\]\s*$)", usual)
        section = next(s for s in sections if f'platform="{platform}"' in s)
        name = re.search(r'(?m)^name="([^"]+)"', section)
        text = f"{text.rstrip()}\n\n" + re.sub(r"(?m)^\[preset\.\d+(\.options)?\]", rf"[preset.{number}\1]", section)
    file.unlink(missing_ok=True)
    file.write_text(text, "utf-8")
    return name[1]


def imported(folder: Path, project: Path, seconds: float) -> str:
    if not (project / "project.godot").is_file():
        raise Problem("There is no project.godot in this game")
    return run(folder, GODOT, "--headless", "--path", str(project), "--import", seconds=seconds)[1]


def export(folder: Path, project: Path, platform: str, name: str, presets: str, seconds: float, **_) -> dict:
    title, file = PLATFORMS[platform]
    preset = preset_for(project, title, presets)
    log = imported(folder, project, seconds)
    out = folder / "out"
    out.mkdir()
    target = out / file.format(name=name)
    code, said = run(folder, GODOT, "--headless", "--path", str(project), "--export-release", preset, str(target), seconds=seconds)
    log = f"{log}\n{said}".strip()
    if code or not target.is_file():
        raise Problem(errors(said) or errors(log) or "Godot didn't export it, and doesn't say why", log)
    if platform == "macos":
        target.rename(folder / "result")  # a ZIP already
    else:
        with zipfile.ZipFile(folder / "result", "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for path in sorted(p for p in out.rglob("*") if p.is_file() and not p.is_symlink()):
                z.write(path, path.relative_to(out).as_posix())
    # The game is there, but something in it may not work: a script with a mistake is only an error when it runs.
    return {"errors": errors(log), "log": log}


def picture(folder: Path, project: Path, seconds: float, at: float = 3, **_) -> dict:
    log = imported(folder, project, seconds)
    shots = folder / "shots"
    shots.mkdir()
    _, said = run(folder, "xvfb-run", "-a", "-s", "-screen 0 1280x720x24", GODOT, "--path", str(project), "--rendering-method", "gl_compatibility",
                  "--rendering-driver", "opengl3", "--audio-driver", "Dummy", "--resolution", "1280x720", "--fixed-fps", str(FPS),
                  "--write-movie", str(shots / "shot.png"), "--quit-after", str(max(2, int(at * FPS))), seconds=seconds)
    pictures = sorted(shots.glob("shot*.png"))
    if not pictures:
        raise Problem(errors(said) or "The game doesn't show anything", f"{log}\n{said}")
    pictures[-1].rename(folder / "result")
    return {"errors": errors(said)}


def main() -> None:
    folder = Path(sys.argv[1])
    request = json.loads((folder / "request.json").read_text("utf-8"))
    try:
        project = folder / "game"
        unpack(folder / "game.tar", project)
        (folder / "game.tar").unlink()
        said = {"export": export, "picture": picture}[request.pop("op")](folder, project, **request)
    except Problem as e:
        said = {"problem": str(e), "log": e.log}
    except Exception as e:  # noqa: BLE001: whatever it is, somebody waits for an answer
        said = {"problem": f"{type(e).__name__}: {e}"}
    (folder / "answer.json").write_text(json.dumps(said), "utf-8")


if __name__ == "__main__":
    main()
