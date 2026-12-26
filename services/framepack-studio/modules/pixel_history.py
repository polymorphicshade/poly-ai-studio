"""The frames of the video that is being made, on disk instead of in RAM.

A video grows by one section at a time, and a new section is blended with only the frames next to it. Those stay in RAM
as they came from the VAE. All others are final: they go to a temporary file, as the bytes that the MP4 is encoded from.
So a long video needs hardly more RAM than a short one, but some disk space until it is done: 640x640 takes 37 MB for each second.
"""

import tempfile
import threading

import torch

from diffusers_helper.utils import bcthw_to_frames

CHUNK = 16  # frames that are read and converted at once


class PixelHistory:
    def __init__(self, directory, backwards):
        """``backwards``: new sections go before the ones that are there (all models but F1), not after them."""
        self.backwards = backwards
        self.edge = None  # (B, C, T, H, W), the frames that the next section is blended with
        self._stored = []  # (position in the file, number of frames) in the order of the video
        # It has no name on Linux, so nothing is left of it when the process is killed.
        self._file = tempfile.TemporaryFile(dir=directory, prefix="frames_")
        self._end = 0
        self._shape = None  # of a frame: height, width, channels
        self._lock = threading.Lock()  # one thread encodes the video so far while another one adds to it

    def __len__(self):
        return sum(count for _, count in self._stored) + (0 if self.edge is None else self.edge.shape[2])

    def add(self, pixels, keep):
        """``pixels``: a new section, already blended with ``edge``, which it replaces. ``keep``: how many frames the next one overlaps."""
        final = pixels[:, :, keep:] if self.backwards else pixels[:, :, :-keep]
        stored = []
        for start in range(0, final.shape[2], CHUNK):
            frames = bcthw_to_frames(final[:, :, start:start + CHUNK])
            self._shape = tuple(frames.shape[1:])
            with self._lock:
                self._file.seek(self._end)
                self._file.write(frames.numpy())
            stored.append((self._end, len(frames)))
            self._end += frames.numel()
        # New lists and tensors, not changed ones: frames() may be reading the old ones.
        self._stored = stored + self._stored if self.backwards else self._stored + stored
        self.edge = (pixels[:, :, :keep] if self.backwards else pixels[:, :, -keep:]).clone()

    def frames(self):
        """The video as it is now, as uint8 tensors (T, H, W, C) of a few frames each. Goes on working while more is added."""
        return self._read(self._stored, self.edge)

    def _read(self, stored, edge):
        if self.backwards:
            yield from self._edge_frames(edge)
        for position, count in stored:
            data = bytearray(count * self._shape[0] * self._shape[1] * self._shape[2])
            with self._lock:
                self._file.seek(position)
                if self._file.readinto(data) != len(data):
                    raise OSError("The temporary file with the frames of the video is incomplete")
            yield torch.frombuffer(data, dtype=torch.uint8).view(count, *self._shape)
        if not self.backwards:
            yield from self._edge_frames(edge)

    @staticmethod
    def _edge_frames(edge):
        for start in range(0, 0 if edge is None else edge.shape[2], CHUNK):
            yield bcthw_to_frames(edge[:, :, start:start + CHUNK])

    def close(self):
        self.edge, self._stored = None, []
        self._file.close()
