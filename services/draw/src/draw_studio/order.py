"""Excalidraw keeps what lies above what in keys that sort like text, with room between any two: https://github.com/rocicorp/fractional-indexing"""

from __future__ import annotations

from typing import Any

DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
SMALLEST = "A" + "0" * 26


def _whole(key: str) -> str:
    """The part before the fraction. Its first letter says how long it is."""
    head = key[:1]
    if "a" <= head <= "z":
        size = ord(head) - ord("a") + 2
    elif "A" <= head <= "Z":
        size = ord("Z") - ord(head) + 2
    else:
        raise ValueError(f"not a key: {key}")
    if len(key) < size or key == SMALLEST or len(key) > size and key.endswith("0") or not set(key) <= set(DIGITS):
        raise ValueError(f"not a key: {key}")
    return key[:size]


def _next(whole: str) -> str | None:
    head, digits = whole[0], list(whole[1:])
    for i in reversed(range(len(digits))):
        if digits[i] != "z":
            digits[i] = DIGITS[DIGITS.index(digits[i]) + 1]
            return head + "".join(digits)
        digits[i] = "0"
    if head == "Z":
        return "a0"
    if head == "z":
        return None
    head = chr(ord(head) + 1)
    return head + "".join([*digits, "0"] if head > "a" else digits[:-1])


def _before(whole: str) -> str | None:
    head, digits = whole[0], list(whole[1:])
    for i in reversed(range(len(digits))):
        if digits[i] != "0":
            digits[i] = DIGITS[DIGITS.index(digits[i]) - 1]
            return head + "".join(digits)
        digits[i] = "z"
    if head == "a":
        return "Zz"
    if head == "A":
        return None
    head = chr(ord(head) - 1)
    return head + "".join([*digits, "z"] if head < "Z" else digits[:-1])


def _middle(low: str, high: str | None) -> str:
    """A fraction between two others. ``high``: None for the end."""
    if high:
        same = 0
        while same < len(high) and (low[same] if same < len(low) else "0") == high[same]:
            same += 1
        if same:
            return high[:same] + _middle(low[same:], high[same:])
    first = DIGITS.index(low[0]) if low else 0
    last = DIGITS.index(high[0]) if high else len(DIGITS)
    if last - first > 1:
        return DIGITS[(first + last + 1) // 2]
    if high and len(high) > 1:
        return high[0]
    return DIGITS[first] + _middle(low[1:], None)


def between(low: str | None, high: str | None) -> str:
    """A key after ``low`` and before ``high``. None: there is nothing on that side."""
    if low is not None and high is not None and low >= high:
        raise ValueError(f"{low} isn't before {high}")
    if low is None and high is None:
        return "a0"
    if low is None:
        whole = _whole(high)
        if whole == SMALLEST:
            return whole + _middle("", high[len(whole):])
        return whole if whole < high else _before(whole) or whole
    start = _whole(low)
    after = _next(start)
    if high is None:
        return after or start + _middle(low[len(start):], None)
    end = _whole(high)
    if start == end:
        return start + _middle(low[len(start):], high[len(end):])
    return after if after and after < high else start + _middle(low[len(start):], None)


def put_in_order(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gives a key to those without one, so that all of them sort as they are in the list. Returns the ones that were changed."""
    try:
        given = [e.get("index") for e in elements if e.get("index") is not None]
        for key in given:
            _whole(key)
        if any(a >= b for a, b in zip(given, given[1:])):
            raise ValueError("they aren't in order")
        keys, last = [], None
        for i, element in enumerate(elements):
            if element.get("index") is None:
                last = between(last, next((e["index"] for e in elements[i:] if e.get("index") is not None), None))
            else:
                last = element["index"]
            keys.append(last)
    except (ValueError, TypeError):  # somebody else's mistake: begin again
        keys, last = [], None
        for _ in elements:
            keys.append(last := between(last, None))
    changed = [(e, key) for e, key in zip(elements, keys) if e.get("index") != key]
    for element, key in changed:
        element["index"] = key
    return [element for element, _ in changed]
