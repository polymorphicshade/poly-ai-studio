"""Lines a redrawn image up with the original.

The model draws the whole image anew, often moved or scaled by a few pixels. Blended into the original like that, every edge
that crosses the border of the selection would show twice.
"""

from __future__ import annotations

from PIL import Image

from .selection import dilate, outline_width

WORK_SIZE = 1024  # longest side that the movement is measured at
MAX_SHIFT = 0.03  # of the longest side; anything beyond is another picture rather than a movement
MIN_SHIFT = 0.3  # pixels; less isn't visible, and moving an image softens it a little
MIN_OUTSIDE = 0.05  # of the image


def align(original: Image.Image, edited: Image.Image, mask: Image.Image) -> tuple[Image.Image, float]:
    """``edited``, which has the size of ``original``, moved to where the parts outside of ``mask`` match best.

    Also returns by how many pixels at most. 0: it is as it was, because it fits already or no movement was found that
    makes it fit clearly better.
    """
    import cv2
    import numpy as np

    width, height = original.size
    scale = min(1.0, WORK_SIZE / max(width, height))
    # The outline around the selection is only in one of the two.
    outside = 255 - np.asarray(dilate(mask, 2 * outline_width(mask.size)))
    if (outside > 0).mean() < MIN_OUTSIDE:
        return edited, 0.0

    def at(image: np.ndarray, k: float) -> np.ndarray:
        size = (max(16, round(width * k)), max(16, round(height * k)))
        return cv2.resize(image, size, interpolation=cv2.INTER_AREA)

    first, second = (np.asarray(i.convert("RGB").convert("L"), dtype=np.float32) for i in (original, edited))
    move = np.eye(2, 3, dtype=np.float32)  # from a place in the original to the same place in the edited image
    stop = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-5)
    try:
        # Small first, where a few pixels are a fraction of one.
        for k, motion in ((scale / 4, cv2.MOTION_TRANSLATION), (scale, cv2.MOTION_AFFINE)):
            a, b, valid = at(first, k), at(second, k), (at(outside, k) == 255).astype(np.uint8)
            move[:, 2] *= k
            _, move = cv2.findTransformECC(a, b, move, motion, stop, valid, 5)
            move[:, 2] /= k
        fits = _likeness(a, b, valid)
        moved = move.copy()
        moved[:, 2] *= scale
        size = (a.shape[1], a.shape[0])
        flags = cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP
        inside = cv2.warpAffine(valid, moved, size, flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP)
        fits_moved = _likeness(a, cv2.warpAffine(b, moved, size, flags=flags), valid & inside)
    except cv2.error:  # nothing to go by, such as a plain background
        return edited, 0.0

    corners = np.array([[x, y, 1] for x in (0, width) for y in (0, height)], dtype=np.float32)
    shift = float(np.linalg.norm(corners @ move.T - corners[:, :2], axis=1).max())
    if not MIN_SHIFT <= shift <= MAX_SHIFT * max(width, height) or not 1 - fits_moved < 0.9 * (1 - fits):  # also if NaN
        return edited, 0.0
    pixels = cv2.warpAffine(np.asarray(edited), move, (width, height), flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(pixels), round(shift, 1)


def _likeness(a, b, valid) -> float:
    """1 for the same picture, also if one is brighter or has more contrast."""
    import numpy as np

    a, b = a[valid > 0], b[valid > 0]
    return float(np.corrcoef(a, b)[0, 1])
