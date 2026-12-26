"""Long videos (modules/pixel_history.py): only a few frames are in RAM, and what comes out is the same as with all of them."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

torch = pytest.importorskip("torch")
torchvision = pytest.importorskip("torchvision")
av = pytest.importorskip("av")

from diffusers_helper.utils import bcthw_to_frames, save_frames_as_mp4, soft_append_bcthw  # noqa: E402
from modules.pixel_history import PixelHistory  # noqa: E402

KEEP = 33


def pixels(count, seed):
    return torch.empty(1, 3, count, 32, 48, dtype=torch.float16).uniform_(-1.2, 1.2, generator=torch.Generator().manual_seed(seed))


@pytest.mark.parametrize("backwards", [True, False])
def test_the_same_frames_as_with_the_whole_video_in_ram(tmp_path, backwards):
    history, whole, early = PixelHistory(tmp_path, backwards), None, None
    for i, count in enumerate([37, 69, 69, 73]):
        new = pixels(count, i)
        if whole is None:
            whole = joined = new
        elif backwards:
            whole, joined = soft_append_bcthw(new, whole, KEEP), soft_append_bcthw(new, history.edge, KEEP)
        else:
            whole, joined = soft_append_bcthw(whole, new, KEEP), soft_append_bcthw(history.edge, new, KEEP)
        history.add(joined, KEEP)
        assert len(history) == whole.shape[2] and history.edge.shape[2] == KEEP
        assert torch.equal(torch.cat(list(history.frames())), bcthw_to_frames(whole))
        if i == 1:
            early = history.frames(), bcthw_to_frames(whole)
    # What was asked for before more came is still the video as it was then: it is encoded in the background.
    assert torch.equal(torch.cat(list(early[0])), early[1])
    history.close()
    assert not list(tmp_path.iterdir())


def test_the_same_file_as_torchvision_makes(tmp_path):
    frames = bcthw_to_frames(pixels(50, 1))
    assert save_frames_as_mp4(frames.split(16), str(tmp_path / "a.mp4"), fps=29.97, crf=16) == 50
    torchvision.io.write_video(str(tmp_path / "b.mp4"), frames, fps=29.97, video_codec="libx264", options={"crf": "16"})
    assert (tmp_path / "a.mp4").read_bytes() == (tmp_path / "b.mp4").read_bytes()
    with pytest.raises(ValueError):
        save_frames_as_mp4([], str(tmp_path / "c.mp4"))


def test_a_source_video_comes_before_the_generated_one(tmp_path):
    pytest.importorskip("decord")
    # From its file, as other tests put a stand-in in the place of modules.pipelines
    spec = importlib.util.spec_from_file_location("video_tools", Path(__file__).parent.parent / "modules/pipelines/video_tools.py")
    video_tools = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(video_tools)
    source, result = str(tmp_path / "source.mp4"), str(tmp_path / "combined.mp4")
    save_frames_as_mp4([torch.full((40, 64, 128, 3), 250, dtype=torch.uint8)], source, fps=24)
    video_tools.combine_with_source_video(source, iter([torch.zeros(20, 32, 48, 3, dtype=torch.uint8)]), 32, 48, result, 16)
    with av.open(result) as video:
        assert video.streams.video[0].average_rate == 24
        frames = [f.to_ndarray(format="rgb24") for f in video.decode(video=0)]
    assert len(frames) == 60 and frames[0].shape == (32, 48, 3)
    assert [round(float(f.mean()) / 250) for f in frames] == [1] * 40 + [0] * 20


def test_the_worker_makes_a_longer_video(tmp_path):
    pytest.importorskip("diffusers")
    runs = [{"model_type": kind, "total_second_length": 4} for kind in ("Original", "Original with Endframe", "F1", "Video", "Video F1")]
    done = subprocess.run([sys.executable, str(Path(__file__).with_name("tiny_worker.py")), str(tmp_path), json.dumps(runs)],
                          capture_output=True, text=True, encoding="utf-8", timeout=110, env={**os.environ, "CUDA_VISIBLE_DEVICES": "-1"})
    results = [json.loads(line[4:]) for line in done.stdout.splitlines() if line.startswith("RUN ")]
    assert len(results) == len(runs), done.stderr[-3000:]
    for run, result in zip(runs, results):
        sections = len(result["sections"])
        assert not result["error"] and sections == 10, run
        # Each section adds 12 frames, and a start image one more for the models that make the end first.
        latents = sections * 3 + (run["model_type"] in ("Original", "Original with Endframe", "F1"))
        assert result["frames"] == latents * 4 - 3, run
        assert result["left"] == [result["name"]], "neither the partial videos nor the frames may be left"
