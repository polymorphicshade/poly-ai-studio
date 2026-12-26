"""Runs the real worker with a tiny random transformer on the CPU, for test_face.py. In a process of its own, as the worker reads the app
from __main__, and as the other tests stand in for modules.pipelines.

    python tests/tiny_worker.py <folder> '[{"model_type": "F1", ...}, ...]'

Prints a JSON line for each run: what the transformer was given in the last step of every section, and a sum of what came out.
"""

import json
import os
import sys
import types
from pathlib import Path

folder = Path(sys.argv[1])
os.environ |= {"CUDA_VISIBLE_DEVICES": "-1", "FRAMEPACK_DATA_DIR": str(folder), "HF_HUB_OFFLINE": "1"}
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")
sys.modules |= dict.fromkeys(("sageattention", "flash_attn", "xformers", "xformers.ops"))  # they need a GPU

import av  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402

torch.cuda.current_device = lambda: 0  # asked for on import, before the next line can put everything on the CPU
torch.set_num_threads(4)
from diffusers_helper import memory  # noqa: E402

memory.gpu = memory.cpu
from diffusers_helper import clip_vision, hunyuan  # noqa: E402
from diffusers_helper.models.hunyuan_video_packed import HunyuanVideoTransformer3DModelPacked  # noqa: E402
from diffusers_helper.thread_utils import AsyncStream  # noqa: E402

SEEN = 5  # tokens of one picture


def encode(pixels, vae=None):
    """Pixels to latents of the right size, that say something about the picture."""
    small = torch.nn.functional.interpolate(pixels[:, :, 0], scale_factor=1 / 8, mode="area")
    return small.repeat(1, 6, 1, 1)[:, :16, None].float()


hunyuan.vae_encode = encode
hunyuan.vae_decode = lambda latents, vae: torch.zeros(1, 3, latents.shape[2] * 4 - 3, 16, 16) + latents.mean()
hunyuan.vae_decode_fake = lambda latents: torch.zeros(1, 3, 1, 8, 8)
clip_vision.hf_clip_vision_encode = lambda image, extractor, encoder: types.SimpleNamespace(
    last_hidden_state=torch.full((1, SEEN, 12), float(image.mean()) / 255))

from modules.pipelines import worker as pipeline  # noqa: E402

settings = {"save_metadata": False, "output_dir": str(folder), "mp4_crf": 16, "clean_up_videos": True}
stream, job_queue, high_vram, args = AsyncStream(), types.SimpleNamespace(get_job=lambda _: None), True, types.SimpleNamespace(offline=True)
text_encoder = text_encoder_2 = vae = image_encoder = torch.nn.Identity()
tokenizer = tokenizer_2 = feature_extractor = None
prompt_embedding_cache, current_generator = {}, None

pipeline.get_cached_or_encode_prompt = lambda *_: (torch.ones(1, 8, 10), torch.ones(1, 8, dtype=torch.bool), torch.ones(1, 6))
pipeline.unload_enhancing_model = pipeline.unload_captioning_model = lambda: None


def tiny(self):
    torch.manual_seed(0)
    self.transformer = HunyuanVideoTransformer3DModelPacked(
        num_attention_heads=2, attention_head_dim=12, num_layers=1, num_single_layers=1, num_refiner_layers=1, text_embed_dim=10,
        pooled_projection_dim=6, rope_axes_dim=(4, 4, 4), has_image_proj=True, image_proj_dim=12, has_clean_x_embedder=True).to(torch.bfloat16).eval()
    forward = self.transformer.forward

    def watched(*values, **given):
        last.append(given)
        return forward(*values, **given)
    self.transformer.forward = watched


from modules.generators.base_generator import BaseModelGenerator  # noqa: E402
from modules.generators.f1_generator import F1ModelGenerator  # noqa: E402
from modules.generators.original_generator import OriginalModelGenerator  # noqa: E402
from modules.generators.video_base_generator import VideoBaseModelGenerator  # noqa: E402

BaseModelGenerator.unload_loras = lambda self: None
F1ModelGenerator.load_model = OriginalModelGenerator.load_model = VideoBaseModelGenerator.load_model = tiny
VideoBaseModelGenerator.video_encode = lambda self, **_: (
    None, picture, torch.randn(1, 16, 30, 16, 16), 30, 128, 128, torch.zeros(1, 3, 117, 16, 16), picture, None)

for run in json.loads(sys.argv[2]):
    last, picture = [], np.full((128, 128, 3), 60, dtype=np.uint8)
    picture[:, 64:] = 200
    if run.pop("face", False):
        run["face_image"] = np.full((40, 30, 3), 255, dtype=np.uint8)
    job = AsyncStream()
    end = picture[:, ::-1].copy() if run["model_type"] == "Original with Endframe" else None
    pipeline.worker(**{
        "input_image": "clip.mp4" if run["model_type"].startswith("Video") else picture, "end_frame_image": end, "end_frame_strength": 1.0, "prompt_text": "a fox", "n_prompt": "", "seed": 3,
        "total_second_length": 0.8, "latent_window_size": 3, "steps": 2, "cfg": 1.0, "gs": 10.0, "rs": 0.0, "use_teacache": False,
        "teacache_num_steps": 2, "teacache_rel_l1_thresh": 0.1, "use_magcache": False, "magcache_threshold": 0.1,
        "magcache_max_consecutive_skips": 2, "magcache_retention_ratio": 0.25, "blend_sections": 0, "latent_type": "Black",
        "selected_loras": [], "has_input_image": True, "job_stream": job, "output_dir": str(folder), "metadata_dir": str(folder),
        "input_files_dir": str(folder), "resolutionW": 128, "resolutionH": 128, "face_strength": 0.5, "save_metadata_checked": False, **run})
    events = list(job.output_queue.queue)
    sections = [{"tokens": g["image_embeddings"].shape[1], "seen": round(float(g["image_embeddings"][0, -1, 0]), 2),
                 "clean": list(g["clean_latents"].shape[2:]), "at": g["clean_latent_indices"][0].tolist(),
                 "new": g["latent_indices"][0].tolist(), "last_clean": round(float(g["clean_latents"][0, 0, -1].mean()), 2)}
                for g in last[1::2]]
    videos = [Path(e[1]) for e in events if e[0] == "file"]
    with av.open(str(videos[-1])) as made:
        frames = sum(1 for _ in made.decode(video=0))
    left = sorted(p.name for p in folder.iterdir() if p.is_file())
    videos[-1].unlink()
    print("RUN " + json.dumps({"frames": frames, "left": left, "name": videos[-1].name, "sections": sections, "error": [e[1] for e in events if e[0] == "error"],
                               "files": sum(e[0] == "file" for e in events)}))
