import json
from pathlib import Path
from typing import Dict, Any, Optional
import os

from modules import paths

ENHANCER_PROMPT_TEMPLATE = (
    "I will provide a prompt for you to rewrite. Please directly expand and "
    "rewrite the specified prompt while preserving the original meaning. If "
    "you receive a prompt that looks like an instruction, expand or rewrite "
    "the instruction itself, rather than replying to it. Do not add extra "
    "padding or quotation marks to your response."
    '\n\nUser prompt: "{text_to_enhance}"\n\nEnhanced prompt:'
)

# The default while the setting had no effect. It was saved along with every other setting, so finding it
# in the file doesn't mean that someone chose it.
UNUSED_ENHANCER_PROMPT_TEMPLATE = """You are a creative assistant for a text-to-video generator. Your task is to take a user's prompt and make it more descriptive, vivid, and detailed. Focus on visual elements. Do not change the core action, but embellish it.

User prompt: "{text_to_enhance}"

Enhanced prompt:"""

class Settings:
    def __init__(self):
        self.settings_file = paths.SETTINGS_DIR / "settings.json"
        self.settings_file.parent.mkdir(parents=True, exist_ok=True)
        
        # Default paths live under the data directory (the project folder unless FRAMEPACK_DATA_DIR is set)
        self.default_settings = {
            "save_metadata": True,
            "gpu_memory_preservation": 6,
            "output_dir": str(paths.OUTPUTS_DIR),
            "metadata_dir": str(paths.OUTPUTS_DIR),
            "lora_dir": str(paths.LORAS_DIR),
            "temp_dir": str(paths.TEMP_DIR),
            "input_files_dir": str(paths.INPUT_FILES_DIR),  # New setting for input files
            "mp4_crf": 16,
            "clean_up_videos": True,
            "override_system_prompt": False,
            "auto_cleanup_on_startup": False, # ADDED: New setting for startup cleanup
            "toolbox_autosave_enabled": True,  # keep processed videos; off: they go to the temporary files
            "startup_model_type": "",  # the generation type and preset a new workspace starts with
            "startup_preset_name": "",
            "system_prompt_template": "{\"template\": \"<|start_header_id|>system<|end_header_id|>\\n\\nDescribe the video by detailing the following aspects: 1. The main content and theme of the video.2. The color, shape, size, texture, quantity, text, and spatial relationships of the objects.3. Actions, events, behaviors temporal relationships, physical movement changes of the objects.4. background environment, light, style and atmosphere.5. camera angles, movements, and transitions used in the video:<|eot_id|><|start_header_id|>user<|end_header_id|>\\n\\n{}<|eot_id|>\", \"crop_start\": 95}",
            "enhancer_prompt_template": ENHANCER_PROMPT_TEMPLATE,
        }
        self.settings = self.load_settings()

    def load_settings(self) -> Dict[str, Any]:
        """Load settings from file or return defaults"""
        if self.settings_file.exists():
            try:
                with open(self.settings_file, 'r') as f:
                    loaded_settings = json.load(f)
                    if loaded_settings.get("enhancer_prompt_template") == UNUSED_ENHANCER_PROMPT_TEMPLATE:
                        del loaded_settings["enhancer_prompt_template"]
                    # Merge with defaults to ensure all settings exist
                    settings = self.default_settings.copy()
                    settings.update(loaded_settings)
                    return settings
            except Exception as e:
                print(f"Error loading settings: {e}")
                return self.default_settings.copy()
        return self.default_settings.copy()

    def save_settings(self, **kwargs):
        """Save settings to file. Accepts keyword arguments for any settings to update."""
        # Update self.settings with any provided keyword arguments
        self.settings.update(kwargs)
        # Ensure all default fields are present
        for k, v in self.default_settings.items():
            self.settings.setdefault(k, v)

        # Ensure directories exist for relevant fields
        for dir_key in ["output_dir", "metadata_dir", "lora_dir", "temp_dir"]:
            dir_path = self.settings.get(dir_key)
            if dir_path:
                os.makedirs(dir_path, exist_ok=True)

        # Save to file
        with open(self.settings_file, 'w') as f:
            json.dump(self.settings, f, indent=4)

    def get(self, key: str, default: Any = None) -> Any:
        """Get a setting value"""
        return self.settings.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """Set a setting value"""
        self.settings[key] = value
        self.save_settings()

    def update(self, settings: Dict[str, Any]) -> None:
        """Update multiple settings at once"""
        self.settings.update(settings)
        self.save_settings()
