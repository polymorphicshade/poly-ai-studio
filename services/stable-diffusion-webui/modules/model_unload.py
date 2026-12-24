"""Drops every model, so that another app can use the GPU and the RAM. They load again when next used.

Used by POST /sdapi/v1/unload-models (and /api/unload) and the "Unload models" button.
"""

import ctypes
import gc
import sys

from modules import call_queue, devices, errors, script_loading, sd_models, sd_unet, sd_vae, shared


class ModelsInUse(RuntimeError):
    def __init__(self):
        super().__init__("The models are in use. Try again when the current job is done, or use wait=true.")


def unload_models(wait=False):
    """If a job is running or a checkpoint is loading: wait for it, or raise ModelsInUse."""
    if not call_queue.queue_lock.acquire(blocking=wait):
        raise ModelsInUse()

    try:
        # held while the checkpoint loads at startup, which is outside of the queue
        if not sd_models.model_data.lock.acquire(blocking=wait):
            raise ModelsInUse()

        try:
            names = []
            for step in (unload_checkpoints, unload_interrogators, unload_face_restorers, unload_upscalers, unload_controlnet, unload_segment_anything, unload_reactor):
                try:
                    names += step()
                except Exception:
                    errors.report(f"Error in {step.__name__}", exc_info=True)

            gc.collect()
            devices.torch_gc()
            trim_ram()

            return {"unloaded": names, "vram": vram()}
        finally:
            sd_models.model_data.lock.release()
    finally:
        call_queue.queue_lock.release()


def trim_ram():
    """Give freed RAM back to the system. glibc keeps it otherwise."""
    if sys.platform.startswith("linux"):
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except (OSError, AttributeError):
            pass


def vram():
    """Free and total GPU memory, all apps included."""
    import torch

    if not torch.cuda.is_available() or not torch.cuda.is_initialized():
        return None

    free, total = torch.cuda.mem_get_info(devices.get_cuda_device_id())
    return {"free_gb": round(free / 1024 ** 3, 2), "total_gb": round(total / 1024 ** 3, 2)}


def describe(result):
    text = f"Unloaded {', '.join(result['unloaded'])}." if result["unloaded"] else "No models were loaded."
    if result["vram"]:
        text += f" {result['vram']['free_gb']} of {result['vram']['total_gb']} GB VRAM free."

    return text


def unload_checkpoints():
    from modules import sd_hijack

    # A custom unet (e.g. TensorRT) holds its own VRAM. It is activated again for the next picture.
    unet = sd_unet.current_unet
    if unet is not None:
        unet.deactivate()
        sd_unet.current_unet = sd_unet.current_unet_option = None

    names = [f"unet {unet.option.label}"] if unet is not None else []

    # As before the first checkpoint was loaded: whatever needs one next loads the selected one.
    data = sd_models.model_data
    models = list(data.loaded_sd_models)
    data.loaded_sd_models.clear()
    data.sd_model = None
    data.was_loaded_at_least_once = False

    for model in models:
        names.append(model.sd_checkpoint_info.name_for_extra)
        if model.lowvram:
            sd_models.send_model_to_cpu(model)
        sd_hijack.model_hijack.undo_hijack(model)  # it refers to the model's layers
        sd_models.send_model_to_trash(model)

    sd_vae.delete_base_vae()
    sd_vae.clear_loaded_vae()

    return names


def unload_interrogators():
    from modules import deepbooru

    interrogator = shared.interrogator
    models = {"BLIP": interrogator.blip_model, "CLIP": interrogator.clip_model, "DeepDanbooru": deepbooru.model.model}
    interrogator.blip_model = interrogator.clip_model = deepbooru.model.model = None

    return [name for name, model in models.items() if model is not None]


def unload_face_restorers():
    names = []
    for restorer in shared.face_restorers:
        if getattr(restorer, "net", None) is not None:
            restorer.send_model_to(devices.cpu)  # its face detector stays loaded
            restorer.net = None
            names.append(restorer.name())

    return names


def unload_upscalers():
    """The two upscalers with an option to stay loaded."""
    names = []
    for upscaler in {id(x.scaler): x.scaler for x in shared.sd_upscalers}.values():
        if getattr(upscaler, "_cached_model", None) is not None:
            upscaler._cached_model = upscaler._cached_model_config = None
            names.append(upscaler.name)

    ldsr = sys.modules.get("ldsr_model_arch")
    if ldsr is not None and ldsr.cached_ldsr_model is not None:
        ldsr.cached_ldsr_model = None
        names.append("LDSR")

    return names


def extension_modules(attribute, *files):
    """Loaded extension modules from these files that have the attribute. A script can be loaded twice:
    by the webui, and by another file of the extension importing it."""
    modules = {id(x): x for x in [*script_loading.loaded_scripts.values(), *list(sys.modules.values())]}
    return [x for x in modules.values()
            if (getattr(x, "__file__", None) or "").replace("\\", "/").endswith(files) and hasattr(x, attribute)]


def unload_controlnet():
    names = []
    for module in extension_modules("Script", "/scripts/controlnet.py"):
        names += [f"ControlNet {name}" for name in getattr(module.Script, "model_cache", {})]
        module.Script.clear_control_model_cache()

    for module in extension_modules("Preprocessor", "/scripts/supported_preprocessor.py"):
        for preprocessor in module.Preprocessor.all_processors.values():
            try:
                preprocessor.unload()
            except Exception:
                errors.report(f"Error unloading the preprocessor {preprocessor.name}", exc_info=True)

    # ControlNet moves this one to RAM but never back, so it would fail when next used. Dropped, it loads again.
    for module in extension_modules("torchscript_model", "/annotator/densepose/__init__.py"):
        module.torchscript_model = None

    return list(dict.fromkeys(names))


def unload_segment_anything():
    names = []
    for module in extension_modules("clear_cache", "/scripts/sam.py"):
        names += list(getattr(module, "sam_model_cache", {}))
        module.clear_cache()

    return list(dict.fromkeys(names))


def unload_reactor():
    names = []
    for module in extension_modules("FS_MODEL", "/scripts/reactor_swapper.py"):
        if any(getattr(module, name, None) is not None for name in ("FS_MODEL", "ANALYSIS_MODEL", "MASK_MODEL")):
            names.append("ReActor")

        module.FS_MODEL = module.ANALYSIS_MODEL = module.MASK_MODEL = None
        module.CURRENT_FS_MODEL_PATH = module.CURRENT_MASK_MODEL_PATH = None

    return list(dict.fromkeys(names))
