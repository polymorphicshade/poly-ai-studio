import pytest
import torch

from modules import model_unload, shared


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
