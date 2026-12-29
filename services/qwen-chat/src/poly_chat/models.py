"""Turns CHAT_MODEL into files llama.cpp can load: finds, downloads and converts them."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath
from typing import Any, Callable, Iterable, Optional, Union
from urllib.parse import quote, unquote, urlsplit

import httpx

from .config import Settings
from .gguf import has_draft_head, read_weights

HUB = "https://huggingface.co"
HUB_HOSTS = {"huggingface.co", "www.huggingface.co", "hf.co"}
# Tried in this order when no quant is asked for.
PREFERRED = ["UD-IQ4_XS", "Q4_K_M", "IQ4_XS", "Q4_K_S", "Q4_K", "Q8_0"]
QUANT = r"(?:UD-)?(?:I?Q|BF|F|TQ)\d[\w-]*"
SHARD = re.compile(r"-(\d{5})-of-(\d{5})$")
EXPERTS = re.compile(r"\.ffn_(up|down|gate|gate_up)_(ch)?exps")
DRAFT = re.compile(r"mtp[-_.]", re.I)
NOT_A_MODEL = re.compile(r"(mtp|dflash\d?|eagle\d?|dspark|draft)[-_.]|.*(mmproj|imatrix)", re.I)
UNQUANTIZED = {"BF16": "bf16", "F16": "f16", "F32": "f32", "Q8_0": "q8_0"}  # written by the converter itself
GB = 1e9


class ModelError(Exception):
    """The model can't be found, downloaded, converted or loaded. The message is for the user."""


@dataclass(frozen=True)
class HubRef:
    repo: str
    revision: str = "main"
    path: str = ""   # a file, or a folder to look in
    quant: str = ""


@dataclass(frozen=True)
class LocalRef:
    path: Path
    quant: str = ""


@dataclass(frozen=True)
class ModelFiles:
    name: str
    model: Path
    mmproj: Optional[Path] = None  # reads images and video
    draft: Optional[Path] = None   # the MTP head, when it is a file of its own
    mtp: bool = False              # whether there is an MTP head at all


Report = Callable[..., None]  # report("Downloading the model", done=..., total=...)


# ---------------------------------------------------------------------------------- what was asked for

def parse_ref(text: str, models_dir: Path = Path("models")) -> Union[HubRef, LocalRef]:
    """A Hugging Face repo (``owner/name``, optionally ``:QUANT``), a Hugging Face URL, or a local path."""
    text = text.strip().strip("\"'")
    if re.match(r"https?://", text):
        return _parse_url(text)
    for path, quant in _with_quant(text):
        for candidate in (Path(path).expanduser(), models_dir / path):
            if path and candidate.exists():
                return LocalRef(candidate, quant)
    if re.match(r"[./\\~]|[A-Za-z]:[\\/]", text) or text.lower().endswith((".gguf", ".safetensors")):
        raise ModelError(f"The model {text} does not exist. Put the files in CHAT_MODELS_DIR and use their path inside it.")
    m = re.fullmatch(rf"([\w.-]+/[\w.-]+)(?::({QUANT}))?", text, re.I)
    if not m:
        raise ModelError(f"The model {text!r} is not a Hugging Face repo, a Hugging Face URL or an existing path")
    return HubRef(m[1], quant=m[2] or "")


def parse_chosen(text: str, models_dir: Path) -> Union[HubRef, LocalRef]:
    """The same for a model that a request names. Files on the disk only count inside ``models_dir``."""
    ref = parse_ref(text, models_dir)
    if isinstance(ref, LocalRef) and not ref.path.resolve().is_relative_to(models_dir.resolve()):
        raise ModelError(f"{text} is not in the folder for your own models (CHAT_MODELS_DIR)")
    return ref


def _with_quant(text: str) -> Iterable[tuple[str, str]]:
    yield text, ""
    m = re.fullmatch(rf"(.+):({QUANT})", text, re.I)
    if m:
        yield m[1], m[2]


def _parse_url(url: str) -> HubRef:
    parts = urlsplit(url)
    if parts.hostname not in HUB_HOSTS:
        raise ModelError(f"Only models from huggingface.co can be downloaded, not {parts.hostname}")
    path, quant = next(reversed(list(_with_quant(unquote(parts.path).strip("/")))))
    words = path.split("/")
    if len(words) < 2 or words[0] in ("datasets", "spaces"):
        raise ModelError(f"{url} is not a model on Hugging Face")
    repo = "/".join(words[:2])
    if len(words) > 3 and words[2] in ("tree", "blob", "resolve"):
        return HubRef(repo, words[3], "/".join(words[4:]), quant)
    return HubRef(repo, quant=quant)


# ---------------------------------------------------------------------------------- choosing files

def variants(paths: Iterable[str]) -> dict[str, list[str]]:
    """The models among GGUF files: label -> its files, first shard first."""
    found: dict[str, list[str]] = {}
    for path in sorted(paths):
        p = PurePosixPath(path)
        if p.suffix.lower() == ".gguf" and not NOT_A_MODEL.match(p.name):
            found.setdefault(str(p.with_name(SHARD.sub("", p.stem))), []).append(path)
    return found


def pick_variant(found: dict[str, list[str]], quant: str = "") -> list[str]:
    def matches(quant: str) -> list[str]:
        q = quant.lower()
        return sorted((label for label in found if PurePosixPath(label).parent.name.lower() == q
                       or re.search(rf"(^|[-_./]){re.escape(q)}$", label.lower())), key=lambda s: (len(s), s))

    if quant:
        labels = matches(quant)
        if not labels:
            raise ModelError(f"There is no {quant} among the models: {', '.join(PurePosixPath(x).name for x in found)}")
        return found[labels[0]]
    if len(found) > 1:
        for preferred in PREFERRED:
            if labels := matches(preferred):
                return found[labels[0]]
        raise ModelError("There are several models; add one's quant to the name, as in name:Q4_K_M. Found: "
                         + ", ".join(PurePosixPath(x).name for x in found))
    return next(iter(found.values()))


def check_shards(files: list[str]) -> None:
    m = SHARD.search(PurePosixPath(files[0]).stem)
    if m and len(files) != int(m[2]):
        raise ModelError(f"{PurePosixPath(files[0]).name} is one of {int(m[2])} parts, but only {len(files)} are there")


def _beside(model: str, path: str) -> bool:
    """In the model's folder or one above it."""
    return PurePosixPath(path).parent in PurePosixPath(model).parents


def pick_mmproj(paths: Iterable[str], model: str) -> Optional[str]:
    order = ["bf16", "f16", "q8_0"]
    found = [p for p in paths if p.lower().endswith(".gguf") and "mmproj" in PurePosixPath(p).name.lower() and _beside(model, p)]

    def rank(path: str):
        m = re.search(r"(bf16|f16|f32|q8_0)", PurePosixPath(path).stem.lower())
        return (-len(PurePosixPath(path).parts), order.index(m[1]) if m and m[1] in order else len(order), path)

    return min(found, key=rank, default=None)


def pick_draft(sizes: dict[str, int], model: str) -> Optional[str]:
    found = [p for p in sizes if p.lower().endswith(".gguf") and DRAFT.match(PurePosixPath(p).name) and _beside(model, p)]
    return min(found, key=lambda p: (sizes[p], p), default=None)


# ---------------------------------------------------------------------------------- the resolver

class Resolver:
    def __init__(self, settings: Settings, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.settings = settings
        self.transport = transport

    async def prepare(self, report: Report, model: str = "") -> ModelFiles:
        """The files of the model (the configured one by default), downloaded and converted if need be."""
        ref = parse_ref(model or self.settings.model, self.settings.models_dir)
        if isinstance(ref, LocalRef):
            return await self._local(ref, report)
        return await self._from_hub(ref, report)

    # ---------------------------------------------------------------- local files

    async def _local(self, ref: LocalRef, report: Report) -> ModelFiles:
        path = ref.path.resolve()
        if path.is_file():
            if path.suffix.lower() == ".safetensors":
                return await self._convert(path.parent, path.parent.name, report)
            if path.suffix.lower() != ".gguf":
                raise ModelError(f"{path.name} is neither a GGUF nor a safetensors file")
            # Any part of a split model stands for all of it.
            root, label = path.parent, SHARD.sub("", path.stem)
            sizes = _sizes(root, recursive=False)
            files = [p for p in sorted(sizes) if SHARD.sub("", PurePosixPath(p).stem) == label and p.lower().endswith(".gguf")]
        else:
            root, sizes = path, _sizes(path)
            found = variants(sizes)
            if not found:
                if any(p.endswith(".safetensors") for p in sizes):
                    return await self._convert(path, path.name, report)
                raise ModelError(f"There are no GGUF or safetensors files in {path}")
            files = pick_variant(found, ref.quant)
        check_shards(files)
        # For a lone file, or a folder of one quant, the mmproj may be one level up.
        beside = {p: root / p for p in sizes} | {f"../{p}": root.parent / p for p in _sizes(root.parent, recursive=False)}
        return self._assemble(files[0], beside, root / files[0])

    def _assemble(self, first: str, files: dict[str, Path], model: Path) -> ModelFiles:
        here = [p for p in files if not p.startswith("../")]
        mmproj = pick_mmproj(here, first) or next(iter(sorted(
            (p for p in files if p.startswith("../") and "mmproj" in p.lower() and p.lower().endswith(".gguf")),
            key=lambda p: ("bf16" not in p.lower(), p))), None)
        built_in = _has_draft_head(model)
        draft = None if built_in else pick_draft({p: files[p].stat().st_size for p in here}, first)
        return ModelFiles(SHARD.sub("", model.stem), model, files[mmproj] if mmproj else None,
                          files[draft] if draft else None, built_in or bool(draft))

    # ---------------------------------------------------------------- Hugging Face

    def _client(self) -> httpx.AsyncClient:
        headers = {"user-agent": "qwen-chat"}
        if self.settings.hf_token:
            headers["authorization"] = f"Bearer {self.settings.hf_token}"  # httpx drops it when redirected elsewhere
        return httpx.AsyncClient(headers=headers, follow_redirects=True, transport=self.transport,
                                 timeout=httpx.Timeout(30, read=60))

    async def _from_hub(self, ref: HubRef, report: Report) -> ModelFiles:
        root = self.settings.cache_dir / "hub" / ref.repo.replace("/", "--")
        if ref.revision != "main":
            root = root / ("revision-" + re.sub(r"[^\w.-]", "_", ref.revision))
        async with self._client() as client:
            report(f"Looking up {ref.repo}")
            sizes = await self._listing(client, ref, root)
            inside = {p: s for p, s in sizes.items() if not ref.path or p == ref.path or p.startswith(ref.path.rstrip("/") + "/")}
            if not inside:
                raise ModelError(f"{ref.repo} has no {ref.path}")
            if ref.path.lower().endswith(".gguf"):  # any part of a split model stands for all of it
                label = SHARD.sub("", ref.path[:-5])
                files = [p for p in sorted(sizes) if p.lower().endswith(".gguf") and SHARD.sub("", p[:-5]) == label]
            elif found := variants(inside):
                files = pick_variant(found, ref.quant)
            else:
                folder = ref.path if not ref.path.endswith(".safetensors") else str(PurePosixPath(ref.path).parent)
                return await self._from_safetensors(client, ref, root, "" if folder == "." else folder, sizes, report)
            check_shards(files)
            mmproj = pick_mmproj(sizes, files[0])
            wanted = files + ([mmproj] if mmproj else [])
            await self._download(client, ref, root, {p: sizes[p] for p in wanted}, report)
            draft = None
            built_in = _has_draft_head(root / files[0])
            if not built_in and (draft := pick_draft(sizes, files[0])):
                await self._download(client, ref, root, {draft: sizes[draft]}, report)
        return ModelFiles(SHARD.sub("", PurePosixPath(files[0]).stem), root / files[0], root / mmproj if mmproj else None,
                          root / draft if draft else None, built_in or bool(draft))

    async def _from_safetensors(self, client, ref: HubRef, root: Path, folder: str, sizes: dict[str, int], report: Report) -> ModelFiles:
        keep = re.compile(r".*\.(safetensors|json|model|txt|jinja|tiktoken)$", re.I)
        wanted = {p: s for p, s in sizes.items() if str(PurePosixPath(p).parent) == (folder or ".") and keep.match(p)}
        if not any(p.endswith(".safetensors") for p in wanted):
            raise ModelError(f"There are no GGUF or safetensors files in {ref.repo}{'/' + folder if folder else ''}")
        name = ref.repo.split("/")[1]
        if done := self._converted(root / folder, name):  # the originals may have been deleted since
            return done
        await self._download(client, ref, root, wanted, report)
        return await self._convert(root / folder, name, report)

    async def _listing(self, client: httpx.AsyncClient, ref: HubRef, root: Path) -> dict[str, int]:
        """The repo's files and their sizes. When Hugging Face can't be asked, or no longer has the model (or not for you),
        the list from last time, so that what is on disk goes on working."""
        saved = root / ".files.json"

        def from_last_time() -> dict[str, int]:
            if saved.exists():
                return json.loads(saved.read_text(encoding="utf-8"))
            return {p: size for p, size in _sizes(root).items() if not p.endswith(".part") and not p.startswith("revision-")}

        if self.settings.offline:
            if known := from_last_time():
                return known
            raise ModelError(f"{ref.repo} is not on disk, and OFFLINE=1 keeps it from being downloaded")
        url: Optional[str] = f"{HUB}/api/models/{ref.repo}/tree/{quote(ref.revision, safe='')}?recursive=true"
        sizes: dict[str, int] = {}
        try:
            while url:
                r = await client.get(url)
                if r.status_code in (401, 403, 404):
                    if known := from_last_time():
                        return known
                    raise ModelError(f"Hugging Face has no model {ref.repo} (revision {ref.revision}), or it is private or gated "
                                     "and needs HF_TOKEN")
                r.raise_for_status()
                sizes |= {f["path"]: f["size"] for f in r.json() if f["type"] == "file"}
                url = r.links.get("next", {}).get("url")
        except httpx.HTTPError as e:
            if known := from_last_time():
                return known
            raise ModelError(f"Could not reach Hugging Face: {e or type(e).__name__}") from e
        root.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps(sizes), encoding="utf-8")
        return sizes

    async def _download(self, client: httpx.AsyncClient, ref: HubRef, root: Path, files: dict[str, int], report: Report) -> None:
        # Only whole files get their final name, so a file of another size is from before the repo was updated. That is no
        # reason to download a model again, unless a part of it is missing: old and new parts don't go together.
        if all((root / p).exists() for p in files):
            return
        missing = {p: size for p, size in files.items() if not (root / p).exists() or (root / p).stat().st_size != size}
        if self.settings.offline:
            raise ModelError(f"{', '.join(PurePosixPath(p).name for p in missing)} of {ref.repo} is not on disk, and OFFLINE=1 "
                             "keeps it from being downloaded")
        parts = {p: root / (p + ".part") for p in missing}
        done = sum(part.stat().st_size for part in parts.values() if part.exists())
        total = sum(missing.values())
        root.mkdir(parents=True, exist_ok=True)
        _check_space(root, total - done, f"download {ref.repo}")

        def progress(new: int) -> None:
            nonlocal done
            done += new
            report(f"Downloading {ref.repo}", done=done, total=total)

        progress(0)
        for path, size in missing.items():
            parts[path].parent.mkdir(parents=True, exist_ok=True)
            url = f"{HUB}/{ref.repo}/resolve/{quote(ref.revision, safe='')}/{quote(path)}"
            await self._fetch(client, url, parts[path], size, progress)
            os.replace(parts[path], root / path)

    async def _fetch(self, client: httpx.AsyncClient, url: str, part: Path, size: int, progress: Callable[[int], None]) -> None:
        """Downloads one file, continuing where an earlier attempt stopped."""
        failures = 0
        while True:
            have = part.stat().st_size if part.exists() else 0
            if have > size:
                part.unlink()
                progress(-have)
                have = 0
            if have == size and part.exists():
                return
            try:
                async with client.stream("GET", url, headers={"range": f"bytes={have}-"} if have else {}) as r:
                    if r.status_code in (401, 403):
                        raise ModelError("Hugging Face refused the download: accept the model's terms on its page and set HF_TOKEN")
                    if r.status_code == 404:
                        raise ModelError(f"Hugging Face no longer has {part.name.removesuffix('.part')}")
                    r.raise_for_status()
                    if have and r.status_code != 206:  # it starts over from the beginning
                        progress(-have)
                        have = 0
                    with open(part, "ab" if have else "wb") as f:
                        async for chunk in r.aiter_bytes(4 * 1024 * 1024):
                            await asyncio.to_thread(f.write, chunk)
                            progress(len(chunk))
                            failures = 0
                if part.stat().st_size < size:
                    raise httpx.ReadError("the connection closed early")
            except httpx.HTTPError as e:
                failures += 1
                if failures >= 5:
                    raise ModelError(f"The download stopped: {e or type(e).__name__}. It continues from there next time.") from e
                await asyncio.sleep(2 ** failures)
            except OSError as e:
                raise ModelError(f"Could not save the download: {e}") from e

    # ---------------------------------------------------------------- safetensors

    def _converted_dir(self, folder: Path, name: str) -> Path:
        key = hashlib.sha256(str(folder.resolve()).encode()).hexdigest()[:8]
        return self.settings.cache_dir / "converted" / f"{name}-{key}"

    def _converted(self, folder: Path, name: str) -> Optional[ModelFiles]:
        out = self._converted_dir(folder, name)
        model = out / f"{name}-{self.settings.quantize}.gguf"
        if not model.exists():
            return None
        source, made_from = _fingerprint(folder), model.with_suffix(".source")
        if source and (not made_from.exists() or made_from.read_text(encoding="utf-8") != source):  # the model was replaced
            return None
        mmproj = out / "mmproj.gguf"
        return ModelFiles(model.stem, model, mmproj if mmproj.exists() else None, None, _has_draft_head(model))

    async def _convert(self, folder: Path, name: str, report: Report) -> ModelFiles:
        """llama.cpp only loads GGUF, so a safetensors model is converted once and the result kept."""
        if done := self._converted(folder, name):
            return done
        if not (folder / "config.json").exists():
            raise ModelError(f"{folder} has safetensors files but no config.json. The whole model folder is needed, "
                             "with its config and tokenizer files.")
        script, quantizer = self._converter(), self.settings.tool("llama-quantize")
        quant = self.settings.quantize
        if not script or not (quantizer or quant in UNQUANTIZED):
            raise ModelError("Converting safetensors needs llama.cpp's convert_hf_to_gguf.py and llama-quantize in "
                             "CHAT_LLAMA_DIR (the Docker image has both). Or use a GGUF version of the model.")
        out, source = self._converted_dir(folder, name), _fingerprint(folder)
        out.mkdir(parents=True, exist_ok=True)
        for leftover in out.glob("tmp-*"):  # from a conversion that was killed; it can be over 100 GB
            shutil.rmtree(leftover, ignore_errors=True)
        size = sum(p.stat().st_size for p in folder.glob("*.safetensors"))
        _check_space(out, int(size * (1 if quant in UNQUANTIZED else 1.5)), f"convert {name}")

        with tempfile.TemporaryDirectory(dir=out, prefix="tmp-", ignore_cleanup_errors=True) as tmp:
            whole, vision = Path(tmp) / "model.gguf", Path(tmp) / "vision"
            report(f"Converting {name} to GGUF")
            await _run([self.settings.python, str(script), str(folder), "--outfile", str(whole),
                        "--outtype", UNQUANTIZED.get(quant, "bf16")], "The conversion to GGUF failed")
            if "vision_config" in json.loads((folder / "config.json").read_text(encoding="utf-8")):
                report(f"Converting the vision part of {name}")
                vision.mkdir()
                try:  # into its own folder: the converter adds a prefix to the name
                    await _run([self.settings.python, str(script), str(folder), "--mmproj", "--outfile", str(vision / "model.gguf"),
                                "--outtype", "bf16"], "The vision part could not be converted")
                    os.replace(next(vision.glob("*.gguf")), out / "mmproj.gguf")
                except (ModelError, StopIteration) as e:
                    print(f"{e}\nThe model will work without images.", flush=True)
            if quant not in UNQUANTIZED:
                report(f"Quantizing {name} to {quant}")
                small = Path(tmp) / "quantized.gguf"
                await _run([quantizer, str(whole), str(small), quant], f"Quantizing to {quant} failed")
                whole = small
            os.replace(whole, out / f"{name}-{quant}.gguf")
            (out / f"{name}-{quant}.source").write_text(source, encoding="utf-8")
        return self._converted(folder, name)

    def _converter(self) -> Optional[Path]:
        server = self.settings.tool("llama-server")
        folder = self.settings.llama_dir or (Path(server).parent if server else None)
        script = folder / "convert_hf_to_gguf.py" if folder else None
        return script if script and script.exists() else None


def _has_draft_head(model: Path) -> bool:
    try:
        return has_draft_head(model)
    except (OSError, ValueError) as e:
        raise ModelError(f"{model.name} can't be read: {e}") from e


def weights(files: ModelFiles) -> Optional[tuple[int, int]]:
    """MiB that the model needs on the GPU or in RAM, and how much of that is experts. None if its files don't say."""
    model, label = files.model, SHARD.sub("", files.model.stem)
    try:
        parts = [p for p in model.parent.iterdir() if p.suffix.lower() == ".gguf" and SHARD.sub("", p.stem) == label] if SHARD.search(model.stem) else [model]
        # llama.cpp leaves tables this large on the disk, and reads from them what it needs.
        sizes = [(name, size) for part in parts for name, size in read_weights(part).items() if size <= 4 * 1024**3]
        whole = sum(size for _, size in sizes) + sum(p.stat().st_size for p in (files.mmproj, files.draft) if p)
    except (OSError, ValueError):
        return None
    return whole // 1024**2, sum(size for name, size in sizes if EXPERTS.search(name)) // 1024**2


def _fingerprint(folder: Path) -> str:
    """Tells whether a safetensors model has changed. Empty if there is none."""
    files = sorted((p.name, p.stat().st_size, int(p.stat().st_mtime)) for p in folder.glob("*.safetensors"))
    return json.dumps(files) if files else ""


def _sizes(folder: Path, recursive: bool = True) -> dict[str, int]:
    return {p.relative_to(folder).as_posix(): p.stat().st_size for p in (folder.rglob("*") if recursive else folder.glob("*"))
            if p.is_file()}


def _check_space(folder: Path, needed: int, what: str) -> None:
    free = shutil.disk_usage(folder).free
    if free < needed:
        raise ModelError(f"Not enough disk space to {what}: it needs {needed / GB:.0f} GB and {free / GB:.0f} GB are free")


async def _run(command: list[str], failure: str) -> None:
    """Runs a program, showing its output in the log. Cancelling stops it."""
    # A log line can be a progress bar of any length, so read blocks rather than lines.
    process = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    tail = ""
    try:
        while block := await process.stdout.read(4096):
            text = block.decode("utf-8", "replace")
            print(text, end="", flush=True)
            tail = (tail + text)[-1500:]
        if await process.wait():
            raise ModelError(f"{failure}:\n{tail.strip()}")
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


def on_disk(settings: Settings) -> list[dict[str, Any]]:
    """The models that need no download, by the name to ask for them with: your own files, then downloaded ones."""
    rows: list[dict[str, Any]] = []

    def look(root: Path, own: bool, name_of: Callable[[str], str]) -> None:
        def add(file: str, name: str, files: Iterable[Path]) -> None:
            if model := name_of(file):
                rows.append({"model": model, "name": name, "size_gb": round(sum(f.stat().st_size for f in files) / GB, 1), "own": own})

        paths = [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()]
        found = variants(paths)
        for label, files in found.items():
            try:
                check_shards(files)
            except ModelError:  # still downloading
                continue
            add(files[0], PurePosixPath(label).name, [root / f for f in files])
        if own:  # safetensors are converted when they are first used; each model is a folder
            taken = {PurePosixPath(files[0]).parent for files in found.values()}
            for folder in sorted({PurePosixPath(p).parent for p in paths if p.lower().endswith(".safetensors")} - taken - {PurePosixPath(".")}):
                add(str(folder), folder.name, (root / folder).glob("*.safetensors"))

    if settings.models_dir.is_dir():
        look(settings.models_dir, True, lambda file: file)
    hub = settings.cache_dir / "hub"
    for root in sorted(hub.iterdir()) if hub.is_dir() else []:
        repo = root.name.replace("--", "/", 1)
        look(root, False, lambda file, repo=repo: "" if file.startswith("revision-") else f"https://huggingface.co/{repo}/blob/main/{quote(file)}")
    return rows


def _configured(settings: Settings, rows: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Which of the models on the disk is the configured one, if it is there."""
    def whole(path: PurePath) -> PurePath:  # any part of a split model stands for all of it
        return path.with_name(SHARD.sub("", path.stem)) if path.suffix.lower() == ".gguf" else path

    inside: dict[str, list[Any]] = {}
    try:
        ref = parse_ref(settings.model, settings.models_dir)
        for row in rows:
            other = parse_ref(row["model"], settings.models_dir)
            if isinstance(ref, LocalRef) and isinstance(other, LocalRef):
                wanted, path = ref.path.resolve(), other.path.resolve()
            elif isinstance(ref, HubRef) and isinstance(other, HubRef) and (ref.repo.lower(), ref.revision) == (other.repo.lower(), other.revision):
                wanted, path = PurePosixPath(ref.path), PurePosixPath(other.path)
            else:
                continue
            if whole(path) == whole(wanted):
                return row
            if path.is_relative_to(wanted):
                inside[whole(path).as_posix()] = [row]
        return pick_variant(inside, ref.quant)[0] if inside else None
    except ModelError:
        return None


def choices(settings: Settings, running: str = "") -> dict[str, str]:
    """The models for programs that choose one by its name: name -> what to load. The configured one is first, with nothing to load.

    ``running``: the configured model's name if it runs, which is when it is known for sure."""
    rows = on_disk(settings)
    configured = _configured(settings, rows)
    found = {running or (configured["name"] if configured else describe(settings.model)): ""}
    for row in rows:
        if row is not configured:
            found[row["model"] if row["name"] in found else row["name"]] = row["model"]
    return found


def describe(model: str) -> str:
    """A short name for a model before it is loaded."""
    text = model.strip().strip("\"'").rstrip("/\\")
    return re.split(r"[\\/]", text)[-1].removesuffix(".gguf") or text


def to_json(files: ModelFiles) -> dict[str, Any]:
    return {"name": files.name, "model": str(files.model), "mmproj": str(files.mmproj) if files.mmproj else None,
            "draft": str(files.draft) if files.draft else None, "mtp": files.mtp}
