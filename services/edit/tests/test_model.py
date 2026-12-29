"""The model with a few numbers instead of billions. Needs PyTorch and what is in requirements.txt; without them, these are skipped."""

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("diffusers")
pytest.importorskip("accelerate")

from safetensors.torch import save_file  # noqa: E402

from edit_studio import network, sampler  # noqa: E402
from edit_studio.weights import Net  # noqa: E402

NET = Net(1, 2, 64)


def original(name):
    """Wan's own name for a part, from diffusers'."""
    for old, new in (("attn1", "self_attn"), ("attn2", "cross_attn"), (".to_out.0", ".o"), (".to_", "."), ("ffn.net.0.proj", "ffn.0"), ("ffn.net.2", "ffn.2"), ("norm2", "norm3"),
                     ("condition_embedder.time_proj", "time_projection.1"), ("condition_embedder.text_embedder.linear_", "text_embedding."), ("condition_embedder.time_embedder.linear_", "time_embedding."),
                     ("proj_out", "head.head")):
        name = name.replace(old, new)
    name = name.replace("embedding.1", "embedding.0")
    return "head.modulation" if name == "scale_shift_table" else name.replace("scale_shift_table", "modulation")


@pytest.fixture(scope="module")
def file(tmp_path_factory):
    from diffusers import WanTransformer3DModel

    torch.manual_seed(1)
    model = WanTransformer3DModel(num_attention_heads=1, attention_head_dim=128, num_layers=2, ffn_dim=64, in_channels=16, out_channels=16)
    weights = {original(k): v.contiguous() for k, v in model.state_dict().items()}
    assert "blocks.0.self_attn.q.weight" in weights and "text_embedding.0.weight" in weights and "blocks.1.modulation" in weights
    path = tmp_path_factory.mktemp("weights") / "small.safetensors"
    save_file(weights, path)
    return path, model


def test_without_anything_to_go_by_it_is_wan(file):
    path, theirs = file
    mine = network.load(path, NET, "cpu")
    x, time, text = torch.randn(1, 16, 3, 8, 12), torch.tensor(500), torch.randn(1, 512, 4096)
    with torch.no_grad():
        expected = theirs(x, time.expand(1), text, return_dict=False)[0]
        got = network.predict(mine, x, [], time, text.to(network.DTYPE))
        turned = network.predict(mine, x, [network.tokens(mine, x, 1)], time, text.to(network.DTYPE))
    assert torch.allclose(got, expected, atol=0.05 * expected.abs().max().item())
    assert not torch.allclose(got, turned, atol=1e-3)


def test_phases_are_wans(file):
    theirs = file[1].rope(torch.zeros(1, 16, 3, 8, 12))
    for a, b in zip(network.phases((3, 4, 6), 0, "cpu"), theirs):
        assert torch.allclose(a, b.float(), atol=1e-6)
    assert not torch.allclose(network.phases((3, 4, 6), 1, "cpu")[0], theirs[0].float(), atol=1e-3)


def test_additions(file, tmp_path):
    path, _ = file
    layer, down, up = "blocks.0.attn1.to_q", torch.randn(4, 128), torch.randn(128, 4)
    wans = {"diffusion_model.blocks.0.self_attn.q.lora_down.weight": down, "diffusion_model.blocks.0.self_attn.q.lora_up.weight": up, "diffusion_model.blocks.0.self_attn.q.alpha": torch.tensor(2.0),
            "diffusion_model.blocks.0.self_attn.q.diff_b": torch.ones(128), "diffusion_model.blocks.0.norm3.diff": torch.ones(128), "diffusion_model.head.head.diff": torch.ones(64, 128)}
    kohyas = {"lora_unet__blocks_0_attn1_to_q.lora_down.weight": down, "lora_unet__blocks_0_attn1_to_q.lora_up.weight": up, "lora_unet__blocks_0_attn1_to_q.alpha": torch.tensor(2.0)}
    save_file(wans, tmp_path / "wan.safetensors")
    save_file(kohyas, tmp_path / "kohya.safetensors")
    plain, one, two = (network.load(path, NET, "cpu") for _ in range(3))
    network.add(one, tmp_path / "wan.safetensors")
    network.add(two, tmp_path / "kohya.safetensors")
    x = torch.randn(1, 5, 128, dtype=network.DTYPE)
    before, more = plain.get_submodule(layer)(x), (x.float() @ down.T @ up.T) * 0.5
    assert torch.allclose(two.get_submodule(layer)(x).float() - before.float(), more, atol=0.1)
    assert torch.allclose(one.get_submodule(layer)(x).float() - before.float(), more + 1, atol=0.1)
    assert torch.allclose(one.blocks[0].norm2.weight, plain.blocks[0].norm2.weight + 1) and torch.allclose(one.proj_out.weight, plain.proj_out.weight + 1, atol=0.02)
    save_file({"diffusion_model.blocks.9.self_attn.q.diff_b": torch.ones(128)}, tmp_path / "other.safetensors")
    with pytest.raises(ValueError, match="doesn't fit"):
        network.add(plain, tmp_path / "other.safetensors")


def test_packed_weights(file, tmp_path):
    gguf = pytest.importorskip("gguf")
    from safetensors.torch import load_file

    path, writer = tmp_path / "small.gguf", None
    writer = gguf.GGUFWriter(path, "wan")
    for name, data in load_file(file[0]).items():
        pack = name.endswith("weight") and "attn" in name and data.ndim == 2
        kind = gguf.GGMLQuantizationType.Q8_0 if pack else gguf.GGMLQuantizationType.F32
        writer.add_tensor(name, gguf.quants.quantize(data.float().numpy(), kind) if pack else data.float().numpy(), raw_dtype=kind)
    writer.write_header_to_file()
    writer.write_kv_data_to_file()
    writer.write_tensors_to_file()
    writer.close()
    packed, plain = network.load(path, NET, "cpu"), network.load(file[0], NET, "cpu")
    assert isinstance(packed.blocks[0].attn1.to_q, network.Packed)
    x, text = torch.randn(1, 16, 2, 4, 4), torch.randn(1, 512, 4096, dtype=network.DTYPE)
    with torch.no_grad():
        a, b = (network.predict(m, x, [], torch.tensor(500), text) for m in (packed, plain))
    assert torch.allclose(a, b, atol=0.05 * b.abs().max().item())


@pytest.mark.parametrize("fast, pictures", [(True, 0), (True, 1), (False, 0), (False, 2)])
def test_from_noise_to_a_video(file, fast, pictures):
    model, loaded, steps = network.load(file[0], NET, "cpu"), [], []
    video, text = torch.randn(1, 16, 2, 4, 4), torch.randn(2, 1, 512, 4096, dtype=network.DTYPE)
    made = sampler.sample(lambda half: loaded.append(half) or model, 2, video, [torch.randn(1, 16, 1, 6, 4)] * pictures, text[0], text[1], 4, fast, sampler.Guidance(), 1,
                          lambda step, estimate: steps.append((step, estimate.shape)), lambda: None)
    assert made.shape == video.shape and made.isfinite().all()
    assert loaded == [0, 1] and steps == [(i, video.shape) for i in (1, 2, 3, 4)]


def test_guidance_does_nothing_when_the_words_do_nothing():
    x, v = torch.randn(1, 16, 2, 4, 4), torch.randn(1, 16, 2, 4, 4)
    assert torch.allclose(sampler.guided(x, 0.7, v, v, 4.0), v, atol=1e-4)


def test_many_sources_share_the_known_range():
    assert network.source_ids(2) == [1, 2] and network.source_ids(9)[0] == 1 and network.source_ids(9)[-1] == 5
