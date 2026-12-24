import pytest
import torch

from modules import model_unload, sd_hijack, sd_models, sd_vae, shared


@pytest.mark.parametrize("device_id, index", [(None, 0), ("1", 1)])
def test_vram(monkeypatch, device_id, index):
    """mem_get_info() wants a device with an index, which "cuda" alone doesn't have."""
    asked = []

    def mem_get_info(device):
        asked.append(torch.cuda._utils._get_device_index(device))
        return 6 * 1024 ** 3, 24 * 1024 ** 3

    monkeypatch.setattr(shared.cmd_opts, "device_id", device_id)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(torch.cuda, "is_initialized", lambda: True)
    monkeypatch.setattr(torch.cuda, "current_device", lambda: 0)
    monkeypatch.setattr(torch.cuda, "mem_get_info", mem_get_info)

    assert model_unload.vram() == {"free_gb": 6.0, "total_gb": 24.0}
    assert asked == [index]


def test_checkpoints_are_dropped(monkeypatch):
    """Not moved to RAM, which the other apps on the computer need as well."""
    class Checkpoint(torch.nn.Linear):
        lowvram = False
        sd_checkpoint_info = type("Info", (), {"name_for_extra": "sd15"})

    model, data, unhijacked = Checkpoint(4, 4), sd_models.SdModelData(), []
    data.set_sd_model(model)
    data.was_loaded_at_least_once = True
    monkeypatch.setattr(sd_models, "model_data", data)
    monkeypatch.setattr(sd_hijack.model_hijack, "undo_hijack", unhijacked.append)
    monkeypatch.setattr(sd_vae, "base_vae", {"weights": model.weight})

    assert model_unload.unload_checkpoints() == ["sd15"]
    assert model.weight.device.type == "meta" and unhijacked == [model] and sd_vae.base_vae is None
    assert data.sd_model is None and not data.loaded_sd_models

    # the next use loads the selected checkpoint again
    monkeypatch.setattr(sd_models, "load_model", lambda: data.set_sd_model(model))
    assert data.get_sd_model() is model
    assert model_unload.unload_checkpoints() == ["sd15"] and model_unload.unload_checkpoints() == []
