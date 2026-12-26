from itertools import chain

import torch

from diffusers_helper.utils import resize_and_center_crop, save_frames_as_mp4


def read_frames(reader, height, width, chunk=16):
    """The frames of a decord VideoReader as uint8 tensors (T, H, W, C) of this size, a few at a time."""
    for start in range(0, len(reader), chunk):
        batch = reader.get_batch(range(start, min(start + chunk, len(reader)))).asnumpy()
        yield torch.stack([torch.from_numpy(resize_and_center_crop(frame, target_width=width, target_height=height)) for frame in batch])


def combine_with_source_video(video_path, generated, height, width, output_path, crf_value):
    """Save a source video, resized to the size of the generated one, with the generated frames after it.

    ``generated``: uint8 tensors (T, H, W, C), as PixelHistory.frames() gives them. The result has the frame rate of the source.
    Neither video is ever in memory as a whole.
    """
    import decord

    reader = decord.VideoReader(video_path)
    save_frames_as_mp4(chain(read_frames(reader, height, width), generated), output_path, fps=reader.get_avg_fps(), crf=crf_value)
    print(f"Combined video saved to {output_path}")
