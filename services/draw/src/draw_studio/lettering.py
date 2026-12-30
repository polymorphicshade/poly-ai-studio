"""How much room text takes. Excalidraw measures it in the browser and stores the result, so a drawing that is made here needs it, too."""

from __future__ import annotations

import unicodedata

HAND, NORMAL, CODE = 5, 6, 8  # Excalifont, Nunito and Comic Shanns, as Excalidraw numbers them
FONTS = {"hand": HAND, "normal": NORMAL, "code": CODE}
LINE_HEIGHTS = {1: 1.25, 2: 1.15, 3: 1.2, HAND: 1.25, NORMAL: 1.35, 7: 1.15, CODE: 1.25, 9: 1.15}

# Hundredths of the font size for each character from the space to ~, from the fonts themselves
WIDTHS = {
    HAND: [40, 31, 37, 78, 72, 93, 72, 22, 44, 40, 52, 55, 26, 41, 27, 56, 66, 43, 70, 61, 58, 62, 64, 56, 64, 63, 26, 30, 55, 55, 55, 47, 83, 68, 76, 63, 78, 71, 66, 78, 57, 55, 57, 61, 54, 77, 63,
           77, 70, 77, 74, 62, 86, 73, 59, 79, 63, 56, 83, 47, 59, 50, 51, 67, 60, 58, 56, 50, 60, 54, 50, 56, 57, 24, 33, 53, 22, 66, 53, 60, 54, 54, 41, 54, 55, 55, 52, 69, 59, 53, 57, 50, 30, 54, 67],
    NORMAL: [26, 23, 40, 60, 60, 93, 70, 23, 33, 33, 45, 60, 23, 43, 23, 29, 60, 60, 60, 60, 60, 60, 60, 60, 60, 60, 23, 23, 60, 60, 60, 45, 95, 73, 68, 68, 75, 59, 55, 73, 76, 26, 33, 63, 55, 86, 74,
             77, 64, 77, 67, 62, 61, 73, 69, 110, 66, 60, 59, 32, 29, 32, 60, 50, 36, 53, 59, 46, 59, 53, 34, 59, 57, 24, 24, 51, 30, 86, 57, 56, 59, 59, 36, 48, 36, 56, 52, 84, 53, 52, 47, 36, 27, 36, 60],
    CODE: [55] * 95,
}
SPARE = 1.03  # a little more than needed: too little cuts text off


def line_height(font: int) -> float:
    return LINE_HEIGHTS.get(font, 1.25)


def width(line: str, size: float, font: int) -> float:
    table, total = WIDTHS.get(font, WIDTHS[HAND]), 0
    for char in line:
        plain = unicodedata.normalize("NFD", char)[0]  # an accent takes no room
        if " " <= plain <= "~":
            total += table[ord(plain) - 32]
        elif not unicodedata.combining(plain):
            total += 100 if unicodedata.east_asian_width(plain) in "WF" else 65
    return total / 100 * size * SPARE


def measure(text: str, size: float, font: int) -> tuple[float, float]:
    lines = text.split("\n")
    return max(width(line, size, font) for line in lines), len(lines) * size * line_height(font)


def wrap(text: str, size: float, font: int, most: float) -> str:
    """With lines that aren't wider than ``most``, as far as there is a place to break them."""
    out = []
    for line in text.split("\n"):
        now = ""
        for word in line.split(" "):
            longer = f"{now} {word}" if now else word
            if width(longer, size, font) <= most:
                now = longer
                continue
            if now:
                out.append(now)
            now = word
            while len(now) > 1 and width(now, size, font) > most:  # one that is too long by itself
                fits = next((n for n in range(len(now) - 1, 0, -1) if width(now[:n], size, font) <= most), 1)
                out.append(now[:fits])
                now = now[fits:]
        out.append(now)
    return "\n".join(out)
