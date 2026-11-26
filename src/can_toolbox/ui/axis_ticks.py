"""Where a lane's Y axis puts its minor ticks and its value-table texts (numpy only, no Qt)."""

from __future__ import annotations

import math

import numpy as np


def minor_ticks(low: float, high: float, major_step: float) -> np.ndarray:
    """Minor tick values strictly inside low..high, between the majors (multiples of major_step), majors left out.

    A major step whose leading digit is 2 splits into four intervals (0.5, 1 and 5 split into five), as CANoe's
    ruler does; any other step also splits into five.
    """
    if not (major_step > 0 and math.isfinite(major_step) and math.isfinite(low) and math.isfinite(high)):
        return np.zeros(0)
    if high < low:
        low, high = high, low
    mantissa = major_step / 10 ** math.floor(math.log10(major_step))
    parts = 4 if abs(mantissa - 2.0) < 1e-6 else 5
    step = major_step / parts
    first = math.ceil(low / step - 1e-9)
    last = math.floor(high / step + 1e-9)
    if last < first or last - first > 100_000:
        return np.zeros(0)
    index = np.arange(first, last + 1)
    values = index * step
    # A multiple of the major step is a major tick, not a minor one.
    keep = (index % parts) != 0
    values = values[keep]
    return values[(values > low) & (values < high)]


def enum_ticks(
    choices: dict[int, str],
    scale: float,
    offset: float,
    low: float,
    high: float,
    pixels_per_unit: float,
    min_spacing_px: float,
) -> list[tuple[float, str]]:
    """(physical value, text) of the value-table entries inside low..high, ascending, thinned so neighbours are
    at least min_spacing_px apart; deterministic for equal input."""
    if high < low:
        low, high = high, low
    entries = sorted(
        ((raw * scale + offset, str(text)) for raw, text in choices.items()),
        key=lambda item: (item[0], item[1]),
    )
    shown: list[tuple[float, str]] = []
    last: float | None = None
    for value, text in entries:
        if not low <= value <= high:
            continue
        if last is not None and (value - last) * pixels_per_unit < min_spacing_px:
            continue
        shown.append((value, text))
        last = value
    return shown
