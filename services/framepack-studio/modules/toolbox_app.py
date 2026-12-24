"""Sets up the post-processing toolbox: ``tb_processor`` upscales, interpolates, filters, loops, joins and exports videos."""

import os
import shutil
import sys
import types

from torchvision.transforms.functional import rgb_to_grayscale

# basicsr imports a torchvision module that no longer exists; give it the one function it needs.
functional_tensor = types.ModuleType("functional_tensor")
functional_tensor.rgb_to_grayscale = rgb_to_grayscale
sys.modules.setdefault("torchvision.transforms.functional_tensor", functional_tensor)

from modules import paths
from modules.settings import Settings
from modules.toolbox.message_manager import MessageManager
from modules.toolbox.setup_ffmpeg import setup_ffmpeg
from modules.toolbox.toolbox_processor import VideoProcessor

# Download FFmpeg only when there is neither a bundled copy nor one on PATH (the Docker image ships one).
_ffmpeg = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
if not os.path.exists(paths.FFMPEG_BIN_DIR / _ffmpeg) and not shutil.which(_ffmpeg):
    setup_ffmpeg()

settings = Settings()
tb_processor = VideoProcessor(MessageManager(), settings)
# Where single operations put their results: with the saved videos, or with the temporary files.
tb_processor.set_autosave_mode(settings.get("toolbox_autosave_enabled"), silent=True)
