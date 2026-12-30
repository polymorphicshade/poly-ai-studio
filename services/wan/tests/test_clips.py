"""Image to video with real, tiny models on the CPU: random weights, no download."""

import numpy as np
import pytest
from PIL import Image

torch = pytest.importorskip("torch")
pytest.importorskip("diffusers")

from test_sampler import Words, frames  # noqa: E402

from wan_animate import clips  # noqa: E402
from wan_animate.alpha import AlphaVAE, Mixer, _mixer_names  # noqa: E402
from wan_animate.sampler import Stopped, set_scheduler  # noqa: E402

SIZE = (32, 48)
SETTINGS = {"steps": 6, "guidance": 3.0, "shift": 5.0, "seed": 7, "adapters": lambda stage: {}, "report": lambda message: None}


def small_vae(**more):
    from diffusers import AutoencoderKLWan

    return AutoencoderKLWan(**{"base_dim": 3, "z_dim": 16, "dim_mult": [1, 1, 1, 1], "num_res_blocks": 1, "temperal_downsample": [False, True, True]} | more).eval()


@pytest.fixture(scope="module")
def pipe():
    """diffusers' own pipeline, with both denoisers in it."""
    from diffusers import UniPCMultistepScheduler, WanImageToVideoPipeline, WanTransformer3DModel
    from transformers import UMT5Config, UMT5EncoderModel

    torch.manual_seed(0)
    text = UMT5EncoderModel(UMT5Config(vocab_size=32, d_model=16, d_kv=8, d_ff=16, num_layers=1, num_heads=2)).eval()
    denoisers = [
        WanTransformer3DModel(patch_size=(1, 2, 2), num_attention_heads=2, attention_head_dim=12, in_channels=36, out_channels=16, text_dim=16, freq_dim=256, ffn_dim=32, num_layers=2, cross_attn_norm=True, qk_norm="rms_norm_across_heads", rope_max_seq_len=32).eval()
        for _ in range(2)
    ]
    pipe = WanImageToVideoPipeline(tokenizer=None, text_encoder=text, vae=small_vae(), scheduler=UniPCMultistepScheduler(), transformer=denoisers[0], transformer_2=denoisers[1], boundary_ratio=0.9)
    pipe.tokenizer = Words()
    pipe.set_progress_bar_config(disable=True)
    return pipe


@pytest.fixture
def model(pipe, monkeypatch):
    from types import SimpleNamespace

    model = clips.Clips.__new__(clips.Clips)
    model.device, model.dtype, model.vae, model._alpha, model._pipes = "cpu", torch.float32, pipe.vae, None, {}
    model.eyes = SimpleNamespace(vae=pipe.vae, _execution_device="cpu")
    model.used = []

    def read(prompt, negative, report):
        return pipe.encode_prompt(prompt, negative, negative is not None, max_sequence_length=512)

    def denoiser(stage, adapters, report):
        model.used.append(stage)
        return pipe.transformer if stage == "high" else pipe.transformer_2

    monkeypatch.setattr(model, "_read", read)
    monkeypatch.setattr(model, "_denoiser", denoiser)
    return model


@pytest.mark.parametrize("ends", [False, True])
def test_the_same_as_diffusers(pipe, model, ends):
    first, last = frames(2, SIZE, 1)
    last = last if ends else None
    made = model.make(first, last, "a cat", "blurry", 9, sampler="unipc", on_step=lambda step, preview: preview(), **SETTINGS)
    assert made.shape == (9, SIZE[1], SIZE[0], 3) and model.used[0] == "high" and model.used[-1] == "low"
    set_scheduler(pipe, "unipc", 5.0)
    latents = torch.randn(1, 16, 3, SIZE[1] // 8, SIZE[0] // 8, generator=torch.Generator().manual_seed(7))
    known = pipe(first, "a cat", "blurry", last_image=last, height=SIZE[1], width=SIZE[0], num_frames=9, num_inference_steps=6, guidance_scale=3.0, latents=latents, output_type="np").frames[0]
    assert np.abs(made / 255 - known).max() < 0.01


def test_fast_mode_splits_its_steps_evenly(model):
    model.make(frames(1, SIZE, 1)[0], None, "a cat", "", 5, sampler="euler", on_step=lambda step, preview: None, **SETTINGS | {"steps": 4, "guidance": 1.0})
    assert model.used == ["high", "high", "low", "low"]


def test_stopping(model):
    def stop(step, preview):
        raise Stopped

    with pytest.raises(Stopped):
        model.make(frames(1, SIZE, 1)[0], None, "a cat", "", 5, sampler="euler", on_step=stop, **SETTINGS)


def test_transparency(model, tmp_path):
    """With a made-up checkpoint in Wan-Alpha's layout: a few layers have a LoRA, the others are as in Wan's VAE."""
    vae = small_vae(base_dim=4, dim_mult=[1, 2, 4, 4], num_res_blocks=2)
    mixer = Mixer(16, 16)
    names = {}
    for name in mixer.state_dict():
        old = name.replace("conv_in.", "conv1.").replace("norm_out.", "head.0.").replace("conv_out.", "head.2.")
        for new, was in {".norm1.": ".residual.0.", ".conv1.": ".residual.2.", ".norm2.": ".residual.3.", ".conv2.": ".residual.6."}.items():
            old = old.replace(new, was) if old.startswith("middle.") else old
        names[name] = f"middle.block.{old}"
        assert _mixer_names(names[name]) == name
    weights = {names[name]: value for name, value in mixer.state_dict().items()}
    up, down = torch.randn(vae.decoder.conv_in.out_channels, 2, 1, 1, 1), torch.randn(2, 16, 3, 3, 3)
    weights |= {"vae_fgr.decoder.conv1.conv3D.lora_B.default.weight": up, "vae_fgr.decoder.conv1.conv3D.lora_A.default.weight": down}
    weights |= {"vae_pha.decoder.middle.1.proj.lora_B.default.weight": torch.ones(16, 4, 1, 1), "vae_pha.decoder.middle.1.proj.lora_A.default.weight": torch.ones(4, 16, 1, 1)}
    torch.save(weights | {"pipe.dit.unused": torch.zeros(1)}, tmp_path / "vae.bin")

    own = vae.decoder
    alpha = AlphaVAE(vae, str(tmp_path / "vae.bin"))
    change = alpha.colours.conv_in.weight - own.conv_in.weight
    assert torch.allclose(change[1, 2, 0, 1, 2], (up[1, :, 0, 0, 0] * down[:, 2, 0, 1, 2]).sum() / 2, atol=1e-5)
    proj = alpha.transparency.mid_block.attentions[0].proj.weight - own.mid_block.attentions[0].proj.weight
    assert torch.allclose(proj, torch.ones_like(proj), atol=1e-5)

    model.vae, model.eyes.vae, model._alpha = vae, vae, alpha
    vae.enable_tiling()
    picture = Image.new("RGBA", SIZE)
    picture.paste((255, 0, 0, 255), (8, 8, 24, 40))
    made = model.make(picture, picture, "a cat", "", 9, sampler="euler", on_step=lambda step, preview: preview(), **SETTINGS)
    assert made.shape == (9, SIZE[1], SIZE[0], 4) and vae.decoder is own and vae.use_tiling
