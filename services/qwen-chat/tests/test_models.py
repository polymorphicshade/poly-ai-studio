"""Finding, downloading and converting models, against a pretend Hugging Face."""

import asyncio
import os
from pathlib import Path

import httpx
import pytest

from conftest import gguf, qwen
from poly_chat import models
from poly_chat.config import DEFAULT_MODEL, Settings
from poly_chat import engine
from poly_chat.engine import Engine, EngineError, build_command, place, prompt_cache, read_free_ram, still_to_leave
from poly_chat.models import HubRef, LocalRef, ModelError, ModelFiles, Resolver, choices, on_disk, parse_chosen, parse_ref
from poly_chat.replies import build_request

# The file names of the real repos.
UNSLOTH = [f"{q}/Qwen4-35B-A3B-{q}-0000{n}-of-00002.gguf" for q in ("UD-IQ2_XXS", "UD-IQ4_XS", "UD-Q4_K_XL") for n in (1, 2)] + [
    "BF16/Qwen4-35B-A3B-BF16-00001-of-00001.gguf", "MTP/mtp-Qwen4-35B-A3B-Q4_K.gguf", "MTP/dflash-Qwen4-35B-A3B-Q8_0.gguf",
    "mmproj-BF16.gguf", "mmproj-F16.gguf", "mmproj-F32.gguf", "README.md", "engram/Qwen4-35B-A3B-engram-Q8_0.gguf_file"]
GGML = [f"Qwen4-35B-A3B-{q}-0000{n}-of-00003.gguf" for q in ("Q2_K", "Q4_K", "Q4_K_M") for n in (1, 2, 3)] + [
    "mmproj-Qwen4-35B-A3B-Q8_0.gguf", "mtp-Qwen4-35B-A3B-BF16.gguf", "mtp-Qwen4-35B-A3B-Q4_0.gguf"]


class FakeHub:
    """Serves the files of a folder as a Hugging Face repo, with download resuming."""

    def __init__(self, folder: Path):
        self.folder, self.log, self.offline = folder, [], False
        self.cut, self.cut_after = 0, 10  # how many connections break, and after how many bytes

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.offline:
            raise httpx.ConnectError("no network", request=request)
        path = request.url.path
        if path.startswith("/api/models/"):
            owner_name = "/".join(path.split("/")[3:5])
            root = self.folder / owner_name
            if not root.exists():
                return httpx.Response(401, json={"error": "Repository not found"})
            files = [{"type": "file", "path": p.relative_to(root).as_posix(), "size": p.stat().st_size} for p in root.rglob("*") if p.is_file()]
            return httpx.Response(200, json=files + [{"type": "directory", "path": "x", "size": 0}])
        owner, name, _, _, file = path.strip("/").split("/", 4)
        data = (self.folder / owner / name / file).read_bytes()
        start = int(request.headers.get("range", "bytes=0-")[6:-1])
        self.log.append((file, start))
        if self.cut:
            self.cut -= 1
            data = data[:start + self.cut_after]
        return httpx.Response(206 if start else 200, content=data[start:])


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    for repo, names in {"unsloth/Q-GGUF": UNSLOTH, "ggml-org/Q-GGUF": GGML}.items():
        for name in names:
            # ggml-org keeps the MTP head in a separate file; the first shard says so.
            qwen(tmp_path / "hub" / repo / name, mtp=int(repo.startswith("unsloth")))
    (tmp_path / "hub/ggml-org/Q-GGUF/mtp-Qwen4-35B-A3B-BF16.gguf").write_bytes(b"0" * 500)

    async def no_sleep(_):
        pass

    monkeypatch.setattr(models.asyncio, "sleep", no_sleep)
    return FakeHub(tmp_path / "hub")


@pytest.fixture()
def resolve(hub, settings):
    reports = []

    def run(model, **changes):
        settings.model = model
        for name, value in changes.items():
            setattr(settings, name, value)
        reports.clear()
        return asyncio.run(Resolver(settings, httpx.MockTransport(hub)).prepare(lambda step, **p: reports.append((step, p))))

    run.reports = reports
    return run


@pytest.mark.parametrize("text, expected", [
    (DEFAULT_MODEL, HubRef("unsloth/Qwen4-35B-A3B-GGUF", quant="UD-IQ4_XS")),
    ("Qwen/Qwen4-35B-A3B", HubRef("Qwen/Qwen4-35B-A3B")),
    ("https://huggingface.co/a/b", HubRef("a/b")),
    ("https://huggingface.co/a/b/", HubRef("a/b")),
    ("https://huggingface.co/a/b:Q4_K_M", HubRef("a/b", quant="Q4_K_M")),
    ("https://huggingface.co/a/b/tree/main", HubRef("a/b")),
    ("https://huggingface.co/a/b/tree/main/UD-IQ4_XS", HubRef("a/b", path="UD-IQ4_XS")),
    ("https://huggingface.co/a/b/blob/main/x/y%20z.gguf", HubRef("a/b", path="x/y z.gguf")),
    ("https://hf.co/a/b/resolve/v2/y.gguf?download=true", HubRef("a/b", "v2", "y.gguf")),
])
def test_references(text, expected):
    assert parse_ref(text) == expected


@pytest.mark.parametrize("text", ["nonsense", "./gone.gguf", "/models/gone", "C:\\models\\gone", "gone.gguf", "a/b/c",
                                  "https://example.com/a/b", "https://huggingface.co/datasets/a/b"])
def test_bad_references(text):
    with pytest.raises(ModelError, match="does not exist|is not a|can be downloaded"):
        parse_ref(text)


def test_a_model_that_a_request_names(tmp_path):
    (tmp_path / "models").mkdir()
    for place in ("models/mine.gguf", "secret.gguf"):
        qwen(tmp_path / place)
    assert parse_chosen("mine.gguf", tmp_path / "models") == LocalRef(tmp_path / "models/mine.gguf")
    assert parse_chosen("a/b:Q4_K_M", tmp_path / "models") == HubRef("a/b", quant="Q4_K_M")
    for outside in ("../secret.gguf", str(tmp_path / "secret.gguf")):
        with pytest.raises(ModelError, match="CHAT_MODELS_DIR"):
            parse_chosen(outside, tmp_path / "models")


def test_models_on_disk(settings, tmp_path):
    assert on_disk(settings) == []
    own, hub = settings.models_dir, settings.cache_dir / "hub"
    for file in ("mine.gguf", "mmproj-mine.gguf", "big/big-Q4_K_M-00001-of-00002.gguf", "big/big-Q4_K_M-00002-of-00002.gguf"):
        qwen(own / file)
    (own / "raw").mkdir()
    (own / "raw/model.safetensors").write_bytes(b"x")
    for file in ("a--b-GGUF/x y-Q4_K_M.gguf", "a--b-GGUF/half-00001-of-00002.gguf", "a--b-GGUF/revision-v2/old.gguf", "a--b-GGUF/new.gguf.part"):
        qwen(hub / file)
    rows = on_disk(settings)
    assert [(r["model"], r["name"], r["own"]) for r in rows] == [
        ("big/big-Q4_K_M-00001-of-00002.gguf", "big-Q4_K_M", True), ("mine.gguf", "mine", True), ("raw", "raw", True),
        ("https://huggingface.co/a/b-GGUF/blob/main/x%20y-Q4_K_M.gguf", "x y-Q4_K_M", False)]
    assert parse_chosen(rows[-1]["model"], own) == HubRef("a/b-GGUF", path="x y-Q4_K_M.gguf")
    assert all(parse_chosen(r["model"], own).path.exists() for r in rows[:3])


@pytest.mark.parametrize("model, first", [
    ("a/b-GGUF:Q8_0", "b-Q8_0"), ("a/b-GGUF", "b-Q4_K_M"), ("https://huggingface.co/a/b-GGUF/blob/main/b-Q8_0.gguf", "b-Q8_0"),
    ("big", "big-Q4_K_M"), ("big/big-Q4_K_M-00002-of-00002.gguf", "big-Q4_K_M"), ("mine.gguf", "mine"),
    ("c/d-GGUF:Q8_0", "d-GGUF:Q8_0"), ("a/b-GGUF:Q5_K_M", "b-GGUF:Q5_K_M")])
def test_models_to_choose_from(settings, model, first):
    own, hub = settings.models_dir, settings.cache_dir / "hub"
    for file in (own / "mine.gguf", own / "big/big-Q4_K_M-00001-of-00002.gguf", own / "big/big-Q4_K_M-00002-of-00002.gguf",
                 hub / "a--b-GGUF/b-Q4_K_M.gguf", hub / "a--b-GGUF/b-Q8_0.gguf"):
        qwen(file)
    settings.model = model
    found = choices(settings)
    everything = {"mine", "big-Q4_K_M", "b-Q4_K_M", "b-Q8_0"}
    assert next(iter(found.items())) == (first, "") and set(found) == everything | {first}  # the configured one isn't there twice
    assert all(parse_chosen(ref, own) for ref in found.values() if ref)


def test_two_models_with_the_same_name(settings):
    for repo in ("a--b", "c--d"):
        qwen(settings.cache_dir / "hub" / repo / "same.gguf")
    assert list(choices(settings))[1:] == ["same", "https://huggingface.co/c/d/blob/main/same.gguf"]


def test_local_references(tmp_path):
    (tmp_path / "models/mine").mkdir(parents=True)
    assert parse_ref("mine", tmp_path / "models") == LocalRef(tmp_path / "models/mine")
    assert parse_ref("mine:Q4_K_M", tmp_path / "models") == LocalRef(tmp_path / "models/mine", "Q4_K_M")
    assert parse_ref(str(tmp_path / "models")) == LocalRef(tmp_path / "models")


def test_download(resolve, hub, settings):
    files = resolve("unsloth/Q-GGUF:UD-Q4_K_XL")
    assert files.name == "Qwen4-35B-A3B-UD-Q4_K_XL" and files.model.name == "Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"
    assert files.mmproj.name == "mmproj-BF16.gguf" and files.mtp and files.draft is None
    assert sorted(f for f, _ in hub.log) == sorted([*UNSLOTH[4:6], "mmproj-BF16.gguf"])  # and nothing else
    assert all((settings.cache_dir / "hub/unsloth--Q-GGUF" / f).exists() for f, _ in hub.log)
    step, progress = resolve.reports[-1]
    assert step == "Downloading unsloth/Q-GGUF" and progress["done"] == progress["total"] > 0
    hub.log.clear()
    assert resolve("unsloth/Q-GGUF:UD-Q4_K_XL") == files and hub.log == []
    hub.offline = True  # what has been downloaded works without a connection
    assert resolve("unsloth/Q-GGUF:UD-Q4_K_XL") == files
    with pytest.raises(ModelError, match="Could not reach"):
        resolve("unsloth/other")


def test_a_downloaded_model_outlives_its_repo(resolve, hub, settings):
    files = resolve("unsloth/Q-GGUF:UD-Q4_K_XL")
    hub.log.clear()
    repo = hub.folder / "unsloth/Q-GGUF"
    for p in repo.rglob("*.gguf"):  # updated: every file has another size
        p.write_bytes(p.read_bytes() + b"new")
    assert resolve("unsloth/Q-GGUF:UD-Q4_K_XL") == files and hub.log == []
    repo.rename(repo.with_name("gone"))  # deleted, or made private
    assert resolve("unsloth/Q-GGUF:UD-Q4_K_XL") == files and hub.log == []


def test_parts_of_two_versions_are_not_mixed(resolve, hub):
    files = resolve("unsloth/Q-GGUF:UD-Q4_K_XL")
    files.model.with_name(files.model.name.replace("00001-of", "00002-of")).unlink()
    for p in (hub.folder / "unsloth/Q-GGUF/UD-Q4_K_XL").iterdir():
        p.write_bytes(p.read_bytes() + b"new")
    hub.log.clear()
    resolve("unsloth/Q-GGUF:UD-Q4_K_XL")
    assert sorted(f for f, _ in hub.log) == UNSLOTH[4:6]


def test_offline(resolve, hub, settings):
    with pytest.raises(ModelError, match="unsloth/Q-GGUF is not on disk, and OFFLINE=1"):
        resolve("unsloth/Q-GGUF:UD-Q4_K_XL", offline=True)
    files = resolve("unsloth/Q-GGUF:UD-Q4_K_XL", offline=False)

    def nothing(request):
        raise AssertionError(f"asked for {request.url}")

    online = Resolver(settings, httpx.MockTransport(nothing))
    settings.offline = True
    assert asyncio.run(online.prepare(lambda *_, **__: None)) == files
    (settings.cache_dir / "hub/unsloth--Q-GGUF/.files.json").unlink()  # copied from elsewhere without it
    assert asyncio.run(online.prepare(lambda *_, **__: None)) == files
    hub.log.clear()
    resolve("ggml-org/Q-GGUF:Q2_K", offline=False)
    with pytest.raises(ModelError, match="Q4_K-00001-of-00003.gguf.* of ggml-org/Q-GGUF is not on disk, and OFFLINE=1"):
        resolve("ggml-org/Q-GGUF:Q4_K", offline=True)
    assert Settings.from_env({"HF_HUB_OFFLINE": "1"}).offline and not Settings.from_env({"HF_HUB_OFFLINE": "0"}).offline


@pytest.mark.parametrize("model, expected", [
    ("unsloth/Q-GGUF", "UD-IQ4_XS-00001"), ("unsloth/Q-GGUF:ud-iq2_xxs", "UD-IQ2_XXS-00001"), ("unsloth/Q-GGUF:bf16", "BF16-00001"),
    ("ggml-org/Q-GGUF", "Q4_K_M-00001"), ("ggml-org/Q-GGUF:Q4_K", "Q4_K-00001"),
    ("https://huggingface.co/unsloth/Q-GGUF/tree/main/UD-IQ2_XXS", "UD-IQ2_XXS-00001"),
    ("https://huggingface.co/ggml-org/Q-GGUF/blob/main/Qwen4-35B-A3B-Q2_K-00002-of-00003.gguf", "Q2_K-00001"),
])
def test_which_file(resolve, model, expected):
    assert f"-{expected}-of" in resolve(model).model.name


def test_separate_draft_head(resolve):
    files = resolve("ggml-org/Q-GGUF")
    assert files.mtp and files.draft.name == "mtp-Qwen4-35B-A3B-Q4_0.gguf"  # the smallest
    assert files.mmproj.name == "mmproj-Qwen4-35B-A3B-Q8_0.gguf"


def test_interrupted_downloads_continue(resolve, hub, settings):
    hub.cut = 2
    files = resolve("ggml-org/Q-GGUF:Q2_K")
    assert [start for _, start in hub.log[:3]] == [0, 10, 20]
    original = hub.folder / "ggml-org/Q-GGUF" / files.model.name
    assert files.model.read_bytes() == original.read_bytes() and not list(settings.cache_dir.rglob("*.part"))
    hub.cut, hub.cut_after = 99, 0
    with pytest.raises(ModelError, match="continues from there"):
        resolve("unsloth/Q-GGUF:BF16")


def test_download_errors(resolve, monkeypatch):
    with pytest.raises(ModelError, match="HF_TOKEN"):
        resolve("nobody/nothing")
    with pytest.raises(ModelError, match="no Q3_K_M among the models: .*UD-IQ4_XS"):
        resolve("unsloth/Q-GGUF:Q3_K_M")
    monkeypatch.setattr(models.shutil, "disk_usage", lambda _: type("Usage", (), {"free": 10}))
    with pytest.raises(ModelError, match="Not enough disk space"):
        resolve("unsloth/Q-GGUF")


def test_local_files(resolve, settings):
    root = settings.models_dir
    for n in (1, 2):
        qwen(root / f"repo/UD-IQ4_XS/m-UD-IQ4_XS-0000{n}-of-00002.gguf")
    qwen(root / "repo/mmproj-F16.gguf")
    for model in ("repo", "repo/UD-IQ4_XS", "repo/UD-IQ4_XS/m-UD-IQ4_XS-00002-of-00002.gguf", str(root / "repo")):
        files = resolve(model)
        assert files.model.name == "m-UD-IQ4_XS-00001-of-00002.gguf" and files.mmproj.name == "mmproj-F16.gguf", model
    qwen(root / "plain.gguf", mtp=0)
    files = resolve("plain.gguf")
    assert files.mmproj is None and not files.mtp
    qwen(root / "repo/other-Q8_0.gguf")
    assert resolve("repo:Q8_0").model.name == "other-Q8_0.gguf"
    (root / "repo/UD-IQ4_XS/m-UD-IQ4_XS-00001-of-00002.gguf").unlink()
    with pytest.raises(ModelError, match="one of 2 parts"):
        resolve("repo:UD-IQ4_XS")
    (root / "bad.gguf").write_bytes(b"GGUF")
    with pytest.raises(ModelError, match="can't be read"):
        resolve("bad.gguf")


@pytest.fixture()
def converter(settings, monkeypatch, tmp_path):
    """llama.cpp's programs, replaced by something that writes down the commands and makes empty models."""
    tools = tmp_path / "llama"
    tools.mkdir()
    (tools / "convert_hf_to_gguf.py").touch()
    settings.llama_dir = tools
    monkeypatch.setattr(Settings, "tool", lambda self, name: str(tools / name))
    commands = []

    async def run(command, failure):
        commands.append([Path(c).name for c in command[1:]])
        out = Path(command[command.index("--outfile") + 1] if "--outfile" in command else command[2])
        qwen(out.with_name("mmproj-" + out.name) if "--mmproj" in command else out)

    monkeypatch.setattr(models, "_run", run)
    return commands


def test_safetensors_folder(resolve, settings, converter):
    folder = settings.models_dir / "mine"
    folder.mkdir(parents=True)
    (folder / "model-00001.safetensors").write_bytes(b"weights")
    with pytest.raises(ModelError, match="no config.json"):
        resolve("mine")
    (folder / "config.json").write_text('{"vision_config": {}}')
    files = resolve("mine")
    assert files.name == "mine-Q4_K_M" and files.mmproj.name == "mmproj.gguf" and files.mtp
    assert converter[0][:2] == ["convert_hf_to_gguf.py", "mine"] and converter[0][-1] == "bf16"
    assert "--mmproj" in converter[1] and converter[2] == ["model.gguf", "quantized.gguf", "Q4_K_M"]
    assert [p.name for p in folder.iterdir()] == ["config.json", "model-00001.safetensors"]  # left alone
    assert sorted(p.name for p in files.model.parent.iterdir()) == ["mine-Q4_K_M.gguf", "mine-Q4_K_M.source", "mmproj.gguf"]  # and tidied up
    count = len(converter)
    assert resolve("mine/model-00001.safetensors") == files and len(converter) == count  # only once
    os.utime(folder / "model-00001.safetensors", (4e9, 4e9))
    assert resolve("mine") == resolve("mine") == files
    assert len(converter) == count + 3  # the model was replaced, so once more
    assert resolve("mine", quantize="Q8_0").name == "mine-Q8_0" and converter[-2][-1] == "q8_0"


def test_safetensors_repo(resolve, hub, converter):
    root = hub.folder / "Qwen/Q"
    root.mkdir(parents=True)
    for name in ("config.json", "tokenizer.json", "a.safetensors", "README.md", "picture.png"):
        (root / name).write_text("{}")
    files = resolve("Qwen/Q")
    assert files.name == "Q-Q4_K_M" and files.mmproj is None
    assert {f for f, _ in hub.log} == {"config.json", "tokenizer.json", "a.safetensors"}


def command(settings, **files):
    return build_command(settings, ModelFiles("m", Path("m.gguf"), **files), 1234)


def test_room_for_others(settings):
    assert still_to_leave(8, None) == 8192
    assert still_to_leave(8, {"total_gb": 24, "free_gb": 23.5}) == 7680
    assert still_to_leave(8, {"total_gb": 24, "free_gb": 10}) == 0  # they have it already
    files = ModelFiles("m", Path("m.gguf"))
    assert "--fit-target" not in build_command(settings, files, 1234)
    settings.engine_args = ["--fit-target", "2048"]
    assert build_command(settings, files, 1234, 7680)[-2:] == ["--fit-target", "8704"]  # llama.cpp's own margin comes on top


def test_what_was_read_before_stays_within_the_ram(settings, tmp_path):
    assert [prompt_cache(free) for free in (None, 4_000, 26_000, 200_000)] == [2048, 1024, 3250, 8192]
    (tmp_path / "meminfo").write_text("MemTotal:       32768000 kB\nMemAvailable:   26624000 kB\n")
    assert read_free_ram(str(tmp_path / "meminfo")) == 26000 and read_free_ram(str(tmp_path / "nothing")) is None
    args = build_command(settings, ModelFiles("m", Path("m.gguf")), 1234, ram=26_000)
    assert args[args.index("--cache-ram") + 1] == "3250"
    settings.engine_args = ["-cram", "512"]
    assert "--cache-ram" not in build_command(settings, ModelFiles("m", Path("m.gguf")), 1234)


def test_what_a_model_weighs(tmp_path):
    mib = 1024**2
    first = gguf(tmp_path / "m-00001-of-00002.gguf", {"blk.0.ffn_up_exps.weight": 2 * mib, "blk.0.ffn_up_shexp.weight": mib}, general__architecture="x")
    gguf(tmp_path / "m-00002-of-00002.gguf", {"blk.1.ffn_gate_exps.weight": 3 * mib}, split__no=1)
    gguf(tmp_path / "other.gguf", {"blk.0.ffn_up_exps.weight": mib})
    (tmp_path / "mmproj.gguf").write_bytes(bytes(4 * mib))
    assert models.weights(ModelFiles("m", first, mmproj=tmp_path / "mmproj.gguf")) == (10, 5)
    assert models.weights(ModelFiles("m", tmp_path / "other.gguf")) == (1, 1)
    assert models.weights(ModelFiles("m", tmp_path / "missing.gguf")) is None


@pytest.mark.parametrize("vram,ram,expected", [
    (23_000, 12_000, (False, 0)),       # fits on the GPU, and if llama.cpp finds that it doesn't, only the rest goes to the RAM
    (15_300, 12_000, (False, 7_148)),   # 16 GB of RAM: not all of the experts
    (15_300, 28_000, (True, 17_100)),   # 32 GB
    (15_300, None, (True, 17_100)),     # unknown (Windows)
    (None, 12_000, (False, 0)),
])
def test_experts_only_go_to_the_ram_if_they_fit(vram, ram, expected):
    assert place(20_400, 17_100, vram, ram) == expected
    assert place(20_400, 0, vram, ram)[1] == (7_148 if vram == 15_300 else 0)  # without experts, only what the GPU has no room for


def test_leaving_room_takes_ram(settings, monkeypatch):
    monkeypatch.setattr(engine, "read_vram", lambda: {"free_gb": 23.5, "total_gb": 24})
    monkeypatch.setattr(engine, "weights", lambda files: (20_400, 17_100))
    ram = [28_000]
    monkeypatch.setattr(engine, "read_free_ram", lambda: ram[0])
    it, files = Engine(settings), ModelFiles("m", Path("m.gguf"))
    it.leave_gb = 8
    assert "--moe-cache-fit" in it._command(files, 1234)
    ram[0] = 12_000
    args = it._command(files, 1234)
    assert "--moe-cache-fit" not in args and args[args.index("--fit-target") + 1] == "8704"
    ram[0] = 9_000
    with pytest.raises(EngineError, match="out of memory"):  # the words that the characters look for
        it._command(files, 1234)
    settings.engine_args = ["-ncmoe", "20"]
    assert "--fit-target" in it._command(files, 1234)  # placed by hand
    settings.engine_args, it.leave_gb = [], 0
    assert "--fit-target" not in it._command(files, 1234)  # alone, it always starts


def test_engine_command(settings):
    args = command(settings, mmproj=Path("mmproj.gguf"), mtp=True)
    value = lambda flag: args[args.index(flag) + 1]
    assert value("--model") == str(Path("m.gguf").resolve()) and value("--mmproj") == str(Path("mmproj.gguf").resolve())
    assert value("--ctx-size") == "65536" and value("--port") == "1234" and value("--spec-type") == "draft-mtp"
    assert "--moe-cache-fit" in args and "--spec-draft-model" not in args
    assert value("--media-path") == str((settings.data_dir / "files").resolve())

    args = command(settings, mtp=True, draft=Path("mtp.gguf"))
    assert value("--spec-draft-model") == str(Path("mtp.gguf").resolve()) and "--mmproj" not in args
    assert "--spec-type" not in command(settings)

    settings.engine_args = ["-c", "8192", "--spec-type", "none", "-ncmoe", "10", "--threads", "8"]
    args = command(settings, mtp=True)
    assert "--ctx-size" not in args and "--moe-cache-fit" not in args and args.count("--spec-type") == 1
    assert args[-8:] == settings.engine_args


def test_settings():
    got = Settings.from_env({"CHAT_MODEL": " ", "CHAT_CONTEXT": "", "CHAT_QUANTIZE": "q5_k_m", "CHAT_ENGINE_ARGS": "-a 'b c'"})
    assert got.model == DEFAULT_MODEL and got.context == 65536 and got.quantize == "Q5_K_M" and len(got.engine_args) >= 2
    with pytest.raises(ValueError, match="number of tokens"):
        Settings.from_env({"CHAT_CONTEXT": "64k"})


def test_request_to_the_model():
    messages = [
        {"role": "user", "content": "Look", "attachments": [{"id": "a.png", "kind": "image"}, {"id": "b.mp4", "kind": "video"}]},
        {"role": "assistant", "content": "Nice", "reasoning": "Hmm", "attachments": []},
        {"role": "assistant", "content": "", "reasoning": "", "attachments": []},
        {"role": "user", "content": "Why?", "attachments": []},
    ]
    body = build_request(messages, "xhigh", ["low", "high", "xhigh"])
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["messages"][0]["content"] == [
        {"type": "image_url", "image_url": {"url": "file://a.png"}}, {"type": "input_video", "input_video": {"url": "file://b.mp4"}},
        {"type": "text", "text": "Look"}]
    assert body["messages"][1]["reasoning_content"] == "Hmm" and body["messages"][2]["content"] == "Why?"
    assert body["reasoning_effort"] == "xhigh" and body["temperature"] == 1.0
    off = build_request(messages, "off", ["low", "high"])
    assert off["reasoning_effort"] == "off" and off["temperature"] == 0.7 and off["presence_penalty"] == 1.5
    assert "reasoning_effort" not in build_request(messages, "xhigh", ["low", "high"])  # a model that doesn't know it


def test_reading_gguf(tmp_path):
    assert models.has_draft_head(qwen(tmp_path / "a.gguf")) and not models.has_draft_head(qwen(tmp_path / "b.gguf", mtp=0))
    assert not models.has_draft_head(gguf(tmp_path / "c.gguf", general__architecture="llama"))
    (tmp_path / "d.gguf").write_bytes(b"something else")
    with pytest.raises(ValueError, match="not a GGUF"):
        models.has_draft_head(tmp_path / "d.gguf")
