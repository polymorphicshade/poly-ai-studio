"""The segment loop with a real, tiny pipeline on the CPU: random weights, no download."""

import numpy as np
import pytest
from PIL import Image

torch = pytest.importorskip("torch")
pytest.importorskip("diffusers")

from wan_animate import loras  # noqa: E402
from wan_animate.preview import Previewer  # noqa: E402
from wan_animate.sampler import SAMPLERS, Sampler, Segment, plan, set_scheduler  # noqa: E402

SIZE = (32, 48)
FACE = 16


class Words:
    """In place of the tokenizer, which would be a download."""

    def __call__(self, texts, max_length=512, **_):
        from types import SimpleNamespace

        ids = torch.zeros(len(texts), max_length, dtype=torch.long)
        mask = torch.zeros_like(ids)
        for i, text in enumerate(texts):
            codes = [1 + ord(c) % 30 for c in text[:12]]
            ids[i, : len(codes)] = torch.tensor(codes)
            mask[i, : len(codes)] = 1
        return SimpleNamespace(input_ids=ids, attention_mask=mask)


@pytest.fixture(scope="module")
def pipe():
    from diffusers import AutoencoderKLWan, UniPCMultistepScheduler, WanAnimatePipeline, WanAnimateTransformer3DModel
    from transformers import CLIPImageProcessor, CLIPVisionConfig, CLIPVisionModel, UMT5Config, UMT5EncoderModel

    torch.manual_seed(0)
    vae = AutoencoderKLWan(base_dim=3, z_dim=16, dim_mult=[1, 1, 1, 1], num_res_blocks=1, temperal_downsample=[False, True, True])
    text = UMT5EncoderModel(UMT5Config(vocab_size=32, d_model=16, d_kv=8, d_ff=16, num_layers=1, num_heads=2))
    vision = CLIPVisionModel(CLIPVisionConfig(hidden_size=4, projection_dim=4, num_hidden_layers=2, num_attention_heads=2, image_size=4, intermediate_size=16, patch_size=1))
    transformer = WanAnimateTransformer3DModel(
        patch_size=(1, 2, 2), num_attention_heads=2, attention_head_dim=12, in_channels=36, latent_channels=16, out_channels=16, text_dim=16,
        freq_dim=256, ffn_dim=32, num_layers=2, cross_attn_norm=True, qk_norm="rms_norm_across_heads", image_dim=4, rope_max_seq_len=32,
        motion_encoder_channel_sizes={"4": 16, "8": 16, "16": 16}, motion_encoder_size=FACE, motion_style_dim=8, motion_dim=4,
        motion_encoder_dim=16, face_encoder_hidden_dim=16, face_encoder_num_heads=2, inject_face_latents_blocks=2,
    )
    pipe = WanAnimatePipeline(
        transformer=transformer.eval(), vae=vae.eval(), text_encoder=text.eval(), tokenizer=None, image_encoder=vision.eval(),
        scheduler=UniPCMultistepScheduler(), image_processor=CLIPImageProcessor(crop_size=4, size=4),
    )
    pipe.tokenizer = Words()
    pipe.set_progress_bar_config(disable=True)
    return pipe


def frames(count, size, seed):
    rng = np.random.default_rng(seed)
    return [Image.fromarray(rng.integers(0, 255, (size[1], size[0], 3), np.uint8)) for _ in range(count)]


def inputs(total, replace):
    out = {"poses": frames(total, SIZE, 1), "faces": frames(total, (FACE, FACE), 2), "background": None, "masks": None}
    if replace:
        out |= {"background": frames(total, SIZE, 3), "masks": [Image.fromarray(np.pad(np.full((16, 16), 255, np.uint8), ((8, 24), (8, 8)))) for _ in range(total)]}
    return out


@pytest.mark.parametrize("replace, guidance, carried", [(False, 1.0, 1), (False, 3.0, 5), (True, 1.0, 1), (True, 1.0, 5)])
def test_same_pictures_as_the_pipeline(pipe, replace, guidance, carried):
    segments = [Segment(0, 17, 0), Segment(17 - carried, 17, carried), Segment(2 * (17 - carried), 17, carried)]
    total = segments[-1].start + 17
    given, character = inputs(total, replace), frames(1, SIZE, 4)[0]
    set_scheduler(pipe, "unipc", 5.0)
    made = []
    sampler = Sampler(pipe, character, "hello", "bad", SIZE, 2, guidance, 7, replace, carried)
    for seg in segments:
        part = {k: v and v[seg.start : seg.start + seg.length] for k, v in given.items()}
        made.append(sampler.segment(seg, **part))
    made = np.concatenate(made)

    more = {"background_video": given["background"], "mask_video": given["masks"]} if replace else {}
    expected = pipe(
        image=character, pose_video=given["poses"], face_video=given["faces"], prompt="hello", negative_prompt="bad", height=SIZE[1], width=SIZE[0],
        segment_frame_length=17, prev_segment_conditioning_frames=carried, num_inference_steps=2, guidance_scale=guidance, mode="replace" if replace else "animate",
        generator=torch.Generator("cpu").manual_seed(7), output_type="np", **more,
    ).frames[0]
    assert made.shape == (total, SIZE[1], SIZE[0], 3) == expected.shape
    assert np.abs(made / 255 - expected).max() <= 0.51 / 255


@pytest.mark.parametrize("name", SAMPLERS)
def test_samplers_and_previews(pipe, name):
    set_scheduler(pipe, name, 5.0)
    given = inputs(17, False)
    sampler = Sampler(pipe, frames(1, SIZE, 4)[0], "hello", "", SIZE, 3, 1.0, 1, False, 1)
    previewer, seen = Previewer(pipe), []

    def on_step(step, estimate):
        latents = estimate()
        assert latents.shape == (1, 16, 5, SIZE[1] // 8, SIZE[0] // 8) and torch.isfinite(latents).all()
        seen.append((step, latents, previewer(latents, 30)))

    out = sampler.segment(Segment(0, 17, 0), **given, on_step=on_step)
    assert out.shape[0] == 17 and out.dtype == np.uint8 and [s for s, _, _ in seen] == [1, 2, 3]
    assert all(data.startswith(b"\x89PNG") for _, _, data in seen)


def test_loras_change_the_picture_and_go_again(pipe, tmp_path, monkeypatch):
    pytest.importorskip("peft")
    from safetensors.torch import save_file

    generator, weights = torch.Generator().manual_seed(0), {}
    for name, module in pipe.transformer.named_modules():
        if name.endswith(("attn1.to_q", "attn1.to_v")):
            original = name.replace("attn1.to_", "self_attn.")  # as in Wan's own files, saved with PEFT
            weights[f"base_model.model.{original}.lora_A.weight"] = torch.randn(4, module.in_features, generator=generator)
            weights[f"base_model.model.{original}.lora_B.weight"] = torch.randn(module.out_features, 4, generator=generator)
    assert weights
    (tmp_path / "sub").mkdir()
    save_file(weights, tmp_path / "sub" / "my lora v1.0.safetensors")
    monkeypatch.setattr(loras, "FOLDER", tmp_path)
    assert loras.scan() == ["sub/my lora v1.0"]
    set_scheduler(pipe, "unipc", 5.0)
    given = inputs(17, False)

    def make():
        return Sampler(pipe, frames(1, SIZE, 4)[0], "hello", "", SIZE, 2, 1.0, 1, False, 1).segment(Segment(0, 17, 0), **given)

    plain = make()
    loras.apply(pipe, {"own/sub/my lora v1.0": 1.0}, print)
    strong = make()
    loras.apply(pipe, {"own/sub/my lora v1.0": 0.3}, print)
    weak = make()
    loras.apply(pipe, {}, print)
    assert (plain != strong).any() and (weak != strong).any() and (make() == plain).all()
    with pytest.raises(ValueError, match="There is no LoRA"):
        loras.apply(pipe, {"own/../secret": 1.0}, print)


def test_the_plan():
    for total in range(1, 400):
        for carried in (1, 5):
            for longest in (17, 40, 77):
                segments = plan(total, longest, carried)
                end = segments[-1].start + segments[-1].length
                assert end >= total and all(s.length % 4 == 1 and s.length <= max(17, longest) for s in segments)
                assert len(segments) == 1 or segments[-1].start + carried < total  # none that only repeats
                assert all(b.start == a.start + a.length - carried for a, b in zip(segments, segments[1:]))
    assert plan(77) == [Segment(0, 77, 0)] and len(plan(78)) == 2


@pytest.mark.parametrize("mode", ["animate", "replace"])
def test_a_video_and_then_its_face(pipe, clip, character, tmp_path, monkeypatch, mode):
    """The whole way with the real model code. Only the detector is a stand-in."""
    from wan_animate import engine, mock, pose, video

    monkeypatch.setattr(pose, "FACE_SIZE", FACE)
    monkeypatch.setattr(engine, "output_size", lambda opts, source: SIZE)
    runner = engine.Engine("q4_k_m")
    monkeypatch.setattr(runner, "_detect", lambda image, *_: mock.detect(image))
    monkeypatch.setattr(runner, "load", lambda name, hooks: setattr(runner, "pipe", pipe) or engine.get_variant("q4_k_m"))
    steps, previews = [], []
    hooks = engine.Hooks(tmp_path, progress=lambda step, total: steps.append((step, total)), preview=previews.append)
    opts = engine.Options(mode=mode, seconds=0.8, steps=2, fast=False, relight=False, seed=1, segment_frames=17).validate()
    result = runner.animate(clip, character, "", "", opts, hooks, None, character)
    assert result.info["frames"] == 24 and result.info["face"] | {"pixels": 0} == {"frames": 24, "made_at": 32, "pixels": 0, "found": True}
    assert steps == [(i, 8) for i in range(1, 9)] and len(previews) == 4 and result.seed == 1
    before, after = (list(video.read_frames(f)) for f in (result.extras["before"], result.video))
    assert len(before) == len(after) == 24 and before[0].size == after[0].size == SIZE
    assert any((np.asarray(a) != np.asarray(b)).any() for a, b in zip(before, after))
