"""The generation queue: one job at a time, in order.

A plot is a job of its own (``JobType.GRID``) that only holds its videos together: it queues a job for
each of them and puts their results into one video when they are done (see modules/grid_builder.py).

The jobs that aren't finished are kept in ``queue.json``, with their images in ``queue_images`` and
their videos in the input files folder. After a restart they wait there for :meth:`resume`.
"""

import json
import os
import queue as queue_module  # Renamed to avoid conflicts
import re
import shutil
import tempfile
import threading
import time
import traceback
import uuid
import zipfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
from PIL import Image

from diffusers_helper.thread_utils import AsyncStream, async_run
from modules import loras, paths
from modules.activity import gpu_activity
from modules.memory_management import release_memory
from modules.pipelines.metadata_utils import create_metadata
from modules.settings import Settings


def _run_and_release(worker_function, **params):
    """Run one job's worker, then give back what it used. Only once the worker has returned are its
    large locals (the decoded video, latents, input images) actually unreferenced."""
    stream = params.get("job_stream")
    with gpu_activity.running():
        try:
            worker_function(**params)
        except Exception as e:  # the worker reports its own errors; this one didn't get that far
            if stream is not None:
                stream.output_queue.push(("error", f"{type(e).__name__}: {e}"))
                stream.output_queue.push(("end", None))
            raise
        finally:
            params.clear()
            release_memory()


class JobStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


FINISHED = (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED)


class JobType(Enum):
    SINGLE = "single"
    GRID = "grid"


@dataclass
class Job:
    id: str
    params: Dict[str, Any]
    status: JobStatus = JobStatus.PENDING
    job_type: JobType = JobType.SINGLE
    child_job_ids: List[str] = field(default_factory=list)
    parent_job_id: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    completed_at: Optional[float] = None
    error: Optional[str] = None
    result: Optional[str] = None
    progress_data: Dict = field(default_factory=dict)
    stream: Any = field(default_factory=AsyncStream, repr=False)
    output_id: Optional[str] = None  # The worker's timestamp ID that names the output video, PNG and JSON


# The parameters that are images, kept as files next to the queue, and the ends of those files' names.
IMAGES = {"input_image": "input", "end_frame_image": "end_frame", "face_image": "face"}
# What the copies in input_files/ start with: generate_timestamp(), or the 8 characters an imported queue gets.
OWN_COPY = re.compile(r"\d{6}_\d{6}_\d{3}_\d{1,4}_|[0-9a-f]{8}_")
# What a job read back from a file starts from; anything else in the file is ignored.
PARAMS = {
    "model_type": "Original", "input_image": None, "end_frame_image": None, "end_frame_strength": 1.0, "prompt_text": "",
    "n_prompt": "", "seed": 0, "total_second_length": 6, "latent_window_size": 9, "latent_type": "Black", "steps": 25,
    "cfg": 1.0, "gs": 10.0, "rs": 0.0, "blend_sections": 4, "use_teacache": False, "teacache_num_steps": 25,
    "teacache_rel_l1_thresh": 0.15, "use_magcache": False, "magcache_threshold": 0.1, "magcache_max_consecutive_skips": 2,
    "magcache_retention_ratio": 0.25, "has_input_image": True, "resolutionW": 640, "resolutionH": 640,
    "combine_with_source": False, "num_cleaned_frames": 5, "save_metadata_checked": True,
    "face_image": None, "face_strength": 0.6, "face_hold": False,
}
SEQUENCE_PARAMS = ("sequence_image_paths", "sequence_prompts", "sequence_seconds", "chain_segments", "randomize")
PLOT_PARAMS = ("plot", "plot_cell")  # of a grid job, and of the jobs in it; the worker doesn't take them
VIDEO_MODELS = ("Video", "Video F1")
MODELS = ("Original", "Original with Endframe", "F1", "Sequence", *VIDEO_MODELS)
# FramePack Studio's own names in queue.json, where they differ.
OLD_NAMES = {"prompt_text": "prompt", "n_prompt": "negative_prompt"}


def _jsonable(value) -> bool:
    try:
        json.dumps(value)
        return True
    except (TypeError, ValueError):
        return False


def _is_id(text) -> bool:
    try:
        return str(uuid.UUID(str(text))) == text
    except ValueError:
        return False


class VideoJobQueue:
    def __init__(self, folder=None, settings=None):
        self.queue = queue_module.Queue()
        self.jobs: Dict[str, Job] = {}
        self.settings = settings if settings is not None else Settings()
        folder = Path(folder or paths.DATA_DIR)
        self.file = folder / "queue.json"
        self.images_dir = folder / "queue_images"
        self.lock = threading.RLock()
        self._save_lock = threading.Lock()
        self.saved = self._read_saved()  # unfinished jobs of the last run that nobody resumed yet
        self.worker_function = None  # Will be set from outside
        self.worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self.worker_thread.start()

    @property
    def files_dir(self) -> Path:
        return Path(self.settings.get("input_files_dir") or paths.INPUT_FILES_DIR)

    def set_worker_function(self, worker_function):
        """Set the worker function to use for processing jobs"""
        self.worker_function = worker_function

    # ------------------------------------------------------------------ jobs

    def add_job(self, params, job_type=JobType.SINGLE, child_job_params_list=None):
        """Add a job to the queue and return its ID. A grid job brings the parameters of the jobs in it."""
        job = Job(id=str(uuid.uuid4()), params=params, job_type=job_type)
        children = [Job(id=str(uuid.uuid4()), params=p, parent_job_id=job.id) for p in child_job_params_list or []]
        job.child_job_ids = [c.id for c in children]
        with self.lock:
            for new in [*children, job]:
                self.jobs[new.id] = new
            self.queue.put(job.id)  # a grid's own jobs follow when it is its turn
        self.save()
        return job.id

    def get_job(self, job_id):
        with self.lock:
            return self.jobs.get(job_id)

    def get_all_jobs(self):
        with self.lock:
            return list(self.jobs.values())

    def children(self, job) -> List[Job]:
        with self.lock:
            return [self.jobs[c] for c in job.child_job_ids if c in self.jobs]

    def _cancel(self, job) -> bool:
        if job.status in FINISHED:
            return False
        if job.status == JobStatus.RUNNING and job.job_type != JobType.GRID:
            job.stream.input_queue.push('end')  # the worker stops at its next step
        job.status = JobStatus.CANCELLED
        job.completed_at = time.time()
        for child in self.children(job):
            self._cancel(child)
        return True

    def cancel_job(self, job_id):
        """Cancel a waiting or running job, and with a grid job those in it"""
        with self.lock:
            job = self.jobs.get(job_id)
            cancelled = bool(job) and self._cancel(job)
        if cancelled:
            self.save()
        return cancelled

    def clear_queue(self):
        """Cancel all waiting jobs; returns how many. A grid that already runs is made from what is done."""
        with self.lock:
            waiting = [j for j in self.jobs.values() if j.status == JobStatus.PENDING]
            grids = {j.id for j in waiting if j.job_type == JobType.GRID}
            for job in waiting:
                self._cancel(job)
        if waiting:
            self.save()
        return sum(j.parent_job_id not in grids for j in waiting)

    def clear_finished(self):
        """Take the finished jobs out of the list (their files stay); returns how many."""
        with self.lock:
            # A grid needs its videos until it is finished itself.
            done = [j for j in self.jobs.values() if j.status in FINISHED
                    and not (j.parent_job_id in self.jobs and self.jobs[j.parent_job_id].status not in FINISHED)]
            for job in done:
                del self.jobs[job.id]
        if done:
            self.save()
        return len(done)

    def remove(self, job_id) -> bool:
        """Take one finished job out of the list, and with a grid job those in it."""
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None or job.status not in FINISHED:
                return False
            for gone in [job, *self.children(job)]:
                del self.jobs[gone.id]
        self.save()
        return True

    def get_queue_position(self, job_id):
        """Position in the queue: 0 is running, None neither"""
        with self.lock:
            job = self.jobs.get(job_id)
            if not job or job.status in FINISHED:
                return None
            if job.status == JobStatus.RUNNING:
                return 0
            return 1 + sum(j.status == JobStatus.PENDING and j.job_type != JobType.GRID and j.created_at < job.created_at
                           and j.parent_job_id != job.id for j in self.jobs.values())

    # ------------------------------------------------------------------ keeping the queue

    def _unfinished(self) -> List[Job]:
        """The jobs to keep: the unfinished ones, and the finished ones an unfinished grid needs."""
        with self.lock:
            open_ids = {j.id for j in self.jobs.values() if j.status not in FINISHED}
            return [j for j in self.jobs.values() if j.id in open_ids or j.parent_job_id in open_ids]

    def _record(self, job) -> dict:
        """A job as it is written to queue.json: its metadata, as FramePack Studio does it, and all its parameters."""
        try:
            record = create_metadata(job.params, job.id, {**self.settings.settings, "save_metadata": True}) or {}
        except Exception as e:
            print(f"No metadata for job {job.id}: {e}")
            record = {}
        video = job.params.get("input_image")
        weights = dict(zip(job.params.get("lora_loaded_names") or [], job.params.get("lora_values") or []))
        record.update({
            "id": job.id, "status": job.status.value, "job_type": job.job_type.value, "child_job_ids": job.child_job_ids,
            "parent_job_id": job.parent_job_id, "created_at": job.created_at, "error": job.error, "result": job.result,
            "output_id": job.output_id,
            "input_video": video if isinstance(video, str) else None,
            "loras": {name: float(weights.get(name, 1.0)) for name in job.params.get("selected_loras") or []},
            "params": {k: v for k, v in job.params.items() if k in (*PARAMS, *SEQUENCE_PARAMS, *PLOT_PARAMS)
                       and k not in IMAGES and _jsonable(v)},
        })
        return record

    def _image_file(self, job_id, name) -> Path:
        return self.images_dir / f"{job_id}_{IMAGES[name]}.png"

    def save(self):
        """Write the unfinished jobs to queue.json, and their images next to it"""
        try:
            with self._save_lock:
                jobs = self._unfinished()
                self.images_dir.mkdir(parents=True, exist_ok=True)
                for job in jobs:
                    for name in IMAGES:
                        image, file = job.params.get(name), self._image_file(job.id, name)
                        if isinstance(image, np.ndarray) and not file.exists():
                            Image.fromarray(image).save(file)
                records = {**self.saved, **{job.id: self._record(job) for job in jobs}}
                tmp = self.file.with_suffix(".tmp")
                tmp.write_text(json.dumps(records, indent=2), encoding="utf-8")
                os.replace(tmp, self.file)
                self._clean_up(records)
        except Exception as e:
            print(f"Error saving the queue: {e}")
            traceback.print_exc()

    def _clean_up(self, records):
        """Delete the images and videos that only finished jobs were made from."""
        for file in self.images_dir.glob("*.png"):
            if file.name.split("_")[0] not in records:
                file.unlink(missing_ok=True)
        if not self.files_dir.is_dir():
            return
        used = set()
        for record in records.values():
            given = record.get("params") if isinstance(record.get("params"), dict) else record
            for path in [record.get("input_video"), record.get("input_image_path"), *(given.get("sequence_image_paths") or [])]:
                used.add(re.split(r"[\\/]", str(path))[-1])
        for file in self.files_dir.iterdir():
            # Only copies made for a job: the folder is a setting, so there could be something else in it.
            if not OWN_COPY.match(file.name) or file.name in used or not file.is_file():
                continue
            # A new file may belong to a job that is just being added.
            if time.time() - file.stat().st_ctime > 600:
                file.unlink(missing_ok=True)

    def _read_saved(self) -> dict:
        try:
            records = json.loads(self.file.read_text(encoding="utf-8"))
            return self._open_records(records)
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _open_records(records) -> dict:
        """The jobs in a queue file that still have something to do."""
        if not isinstance(records, dict):
            raise ValueError("Not a queue file")
        records = {k: r for k, r in records.items() if isinstance(r, dict)}
        todo = {k for k, r in records.items() if r.get("status") in ("pending", "running")}
        return {k: r for k, r in records.items() if k in todo or r.get("parent_job_id") in todo}

    @staticmethod
    def _count(records) -> int:
        """The videos to make: a grid counts as those in it."""
        return sum(r.get("status") in ("pending", "running") and r.get("job_type") != "grid" for r in records.values())

    def saved_count(self) -> int:
        return self._count(self.saved)

    def resume(self) -> dict:
        """Queue the jobs that were waiting when the app stopped. Those that can't be loaded stay saved, until discard_saved()."""
        result = self._restore(self.saved, self.images_dir, self.files_dir, own=True)
        self.saved = {job_id: record for job_id, record in self.saved.items() if job_id not in self.jobs}
        self.save()
        return result

    def discard_saved(self) -> int:
        """Forget the jobs that were waiting when the app stopped."""
        count, self.saved = self.saved_count(), {}
        self.save()
        return count

    def _params(self, job_id, record, images: Path, files: Path, own: bool) -> dict:
        """The parameters of a job in a queue file; ValueError if something it needs is missing.

        ``own``: the file is this queue's. The paths in anyone else's only count as names in ``files``.
        """
        given = record.get("params") if isinstance(record.get("params"), dict) else \
            {name: record.get(OLD_NAMES.get(name, name)) for name in (*PARAMS, *SEQUENCE_PARAMS)}
        params = {**PARAMS, **{k: v for k, v in given.items() if k in (*PARAMS, *SEQUENCE_PARAMS, *PLOT_PARAMS)
                               and k not in IMAGES and v is not None}}
        if record.get("job_type") != "grid" and params["model_type"] not in MODELS:
            raise ValueError(f"unknown type {params['model_type']!r}")

        def file_for(path) -> str:
            name = re.split(r"[\\/]", str(path))[-1]
            if own and os.path.isfile(str(path)):
                return str(path)
            if not name or not (files / name).is_file():
                raise ValueError(f"the file {name} is missing")
            if files == self.files_dir:
                return str(files / name)
            self.files_dir.mkdir(parents=True, exist_ok=True)
            return str(shutil.copyfile(files / name, self.files_dir / f"{uuid.uuid4().hex[:8]}_{name}"))

        for name, end in IMAGES.items():
            file = images / f"{job_id}_{end}.png"
            if file.is_file():
                with Image.open(file) as image:
                    params[name] = np.array(image.convert("RGB"))
        if params["model_type"] in VIDEO_MODELS:
            params["input_image"] = params["input_image_path"] = file_for(record.get("input_video") or record.get("input_image_path"))
        elif params["model_type"] == "Sequence":
            paths = params.get("sequence_image_paths") or []
            found = {p: file_for(p) for p in dict.fromkeys(paths) if p}  # randomized, it has some several times and gaps
            params["sequence_image_paths"] = [found.get(p, "") for p in paths]
        elif params["input_image"] is None and params["has_input_image"] and record.get("job_type") != "grid":
            raise ValueError("its start image is missing")

        weights = record.get("loras") if isinstance(record.get("loras"), dict) else {}
        # The worker matches weights to names by position, over all names.
        names = loras.scan(self.settings.get("lora_dir"), [])
        names += [name for name in weights if name not in names]
        params |= {"selected_loras": list(weights), "lora_loaded_names": names, "lora_values": [weights.get(n, 1.0) for n in names]}
        return params | {name: self.settings.get(name) for name in ("output_dir", "metadata_dir", "input_files_dir")}

    def _restore(self, records, images: Path, files: Path, own: bool) -> dict:
        """Queue the jobs of a queue file: {"loaded": how many videos, "problems": [...]}."""
        problems, jobs, now, waiting = [], {}, time.time(), 0
        ordered = sorted(records.items(), key=lambda item: item[1].get("created_at") or 0)
        for i, (job_id, record) in enumerate(ordered):
            with self.lock:  # one that was cancelled or finished is made again
                there = self.jobs.get(job_id)
                if there and any(j.status not in FINISHED for j in (there, self.jobs.get(there.parent_job_id)) if j):
                    waiting += there.job_type != JobType.GRID
                    continue
            try:
                if not _is_id(job_id):
                    raise ValueError("its ID is not valid")
                done = own and record.get("status") == "completed" and os.path.isfile(record.get("result") or "")
                jobs[job_id] = Job(
                    id=job_id, params=self._params(job_id, record, images, files, own),
                    status=JobStatus.COMPLETED if done else JobStatus.PENDING, result=record["result"] if done else None,
                    job_type=JobType.GRID if record.get("job_type") == "grid" else JobType.SINGLE,
                    child_job_ids=list(record.get("child_job_ids") or []), parent_job_id=record.get("parent_job_id"),
                    created_at=now + i / 1e6,  # they go behind the ones already waiting, in their old order
                )
            except Exception as e:
                given = record.get("params") if isinstance(record.get("params"), dict) else {}
                problems.append(f"{given.get('prompt_text') or record.get('prompt_text') or job_id}: {e}")
        if waiting:
            problems.append(f"{waiting} of the videos {'is' if waiting == 1 else 'are'} in the queue already")
        for job in list(jobs.values()):
            if job.job_type == JobType.GRID and not (job.child_job_ids and job.params.get("plot") and all(c in jobs for c in job.child_job_ids)):
                problems.append("A plot could not be loaded, as some of its videos are missing")
                for gone in [job.id, *job.child_job_ids]:
                    jobs.pop(gone, None)
        loose = [j for j in jobs.values() if j.parent_job_id and j.parent_job_id not in jobs]
        for job in loose:  # without their plot they are ordinary videos
            job.parent_job_id = None
        loaded = sum(j.job_type != JobType.GRID and j.status == JobStatus.PENDING for j in jobs.values())
        with self.lock:
            self.jobs.update(jobs)
            for job in jobs.values():
                if not job.parent_job_id:
                    self.queue.put(job.id)
        self.save()
        return {"loaded": loaded, "problems": problems}

    def export_zip(self, output_path) -> int:
        """Write the unfinished jobs with their images and videos to a zip file; returns how many videos they make."""
        jobs = self._unfinished()
        records = {**self.saved, **{job.id: self._record(job) for job in jobs}}
        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as archive:
            files = set()
            for job_id, record in records.items():
                # Results stay here, so a plot makes all of its videos again.
                record = records[job_id] = {**record, "status": "pending", "result": None}
                record["params"] = params = dict(record.get("params") or {})
                videos = [record.get("input_video")] if record.get("input_video") else []
                keyframes = params.get("sequence_image_paths") or []
                files.update(str(self.files_dir / re.split(r"[\\/]", str(p))[-1]) if not os.path.isfile(str(p)) else str(p) for p in [*videos, *keyframes])
                if videos:
                    record["input_video"] = os.path.basename(videos[0])
                if keyframes:
                    params["sequence_image_paths"] = [os.path.basename(p) for p in keyframes]
                for name in IMAGES:
                    if self._image_file(job_id, name).is_file():
                        archive.write(self._image_file(job_id, name), f"queue_images/{self._image_file(job_id, name).name}")
            for file in sorted(files):
                if os.path.isfile(file):
                    archive.write(file, f"input_files/{os.path.basename(file)}")
            archive.writestr("queue.json", json.dumps(records, indent=2))
        return self._count(records)

    def import_file(self, path) -> dict:
        """Queue the unfinished jobs of an exported zip, or of a queue.json whose images are still here."""
        if not zipfile.is_zipfile(path):
            records = json.loads(Path(path).read_text(encoding="utf-8"))
            return self._restore(self._open_records(records), self.images_dir, self.files_dir, own=False)
        with tempfile.TemporaryDirectory(prefix="queue-import-") as temp, zipfile.ZipFile(path) as archive:
            for folder in ("queue_images", "input_files"):
                (Path(temp) / folder).mkdir()
            for member in archive.infolist():
                folder, _, name = member.filename.replace("\\", "/").rpartition("/")
                if not member.is_dir() and folder in ("queue_images", "input_files"):
                    with archive.open(member) as source, open(Path(temp) / folder / name, "wb") as target:
                        shutil.copyfileobj(source, target)
            try:
                records = json.loads(archive.read("queue.json"))
            except KeyError:
                raise ValueError("There is no queue.json in it")
            return self._restore(self._open_records(records), Path(temp) / "queue_images", Path(temp) / "input_files", own=False)

    # ------------------------------------------------------------------ working through it

    def _worker_loop(self):
        """Worker thread that processes jobs from the queue"""
        while True:
            try:
                self._finish_grids()
                try:
                    job_id = self.queue.get(timeout=1.0)
                except queue_module.Empty:
                    continue
                with self.lock:
                    job = self.jobs.get(job_id)
                    if not job or job.status != JobStatus.PENDING:  # cancelled or removed
                        continue
                    job.status = JobStatus.RUNNING
                    job.started_at = time.time()
                    if job.job_type == JobType.GRID:
                        self._put_first([c.id for c in self.children(job) if c.status == JobStatus.PENDING])
                        continue
                self._run(job)
            except Exception as e:
                print(f"Error in worker loop: {e}")
                traceback.print_exc()
                time.sleep(0.5)  # Prevent tight loop on error

    def _put_first(self, job_ids):
        """Put jobs in front of the waiting ones"""
        waiting = []
        while True:
            try:
                waiting.append(self.queue.get_nowait())
            except queue_module.Empty:
                break
        for job_id in [*job_ids, *waiting]:
            self.queue.put(job_id)

    def _run(self, job):
        """Run a job's worker and follow what it reports"""
        try:
            if self.worker_function is None:
                raise ValueError("Worker function not set. Call set_worker_function() first.")
            params = {k: v for k, v in job.params.items() if k not in PLOT_PARAMS}
            async_run(_run_and_release, self.worker_function, **params, job_stream=job.stream)
            del params
            while job.status != JobStatus.CANCELLED:
                item = job.stream.output_queue.pop()
                if item is None:
                    time.sleep(0.02)
                    continue
                flag, data = item
                with self.lock:
                    if flag == 'file':
                        job.result = data
                    elif flag == 'job_id':
                        job.output_id = data
                    elif flag == 'error':
                        # The worker reports the traceback, then still sends 'end'; keep its last line.
                        lines = str(data).strip().splitlines()
                        job.error = lines[-1] if lines else "Generation failed"
                    elif flag == 'progress':
                        preview, desc, html = data
                        job.progress_data = {'preview': preview, 'desc': desc, 'html': html}
                if flag == 'end':
                    break
        except Exception as e:
            print(f"Error processing job {job.id}: {e}")
            traceback.print_exc()
            job.error = str(e)
        with self.lock:
            if job.status == JobStatus.RUNNING:
                job.status = JobStatus.FAILED if job.error else JobStatus.COMPLETED
                job.completed_at = time.time()
        self.save()

    def _finish_grids(self):
        """Make the plots whose videos are all done"""
        with self.lock:
            ready = [(job, self.children(job)) for job in self.jobs.values()
                     if job.job_type == JobType.GRID and job.status == JobStatus.RUNNING
                     and all(c.status in FINISHED for c in self.children(job))]
        for job, children in ready:
            error, cancelled = None, not children or all(c.status == JobStatus.CANCELLED for c in children)
            if not cancelled:
                try:
                    from modules.grid_builder import make_grid
                    job.output_id, job.result = make_grid(job, children, self.settings)
                except Exception as e:
                    traceback.print_exc()
                    error = str(e)
            with self.lock:
                if job.status == JobStatus.RUNNING:
                    job.status = JobStatus.CANCELLED if cancelled else JobStatus.FAILED if error else JobStatus.COMPLETED
                    job.error, job.completed_at = error, time.time()
            self.save()
