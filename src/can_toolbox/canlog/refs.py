"""Light identifiers shared by the engine and the GUI (no NumPy or Numba import)."""

from __future__ import annotations

from dataclasses import dataclass

BUS_KEY = -1                     # SignalRef.key of the bus signals: no CAN identifier is negative
BUS_MESSAGE = "Bus"
BUS_LOAD_SIGNAL = "Bus load"


@dataclass(frozen=True)
class SignalRef:
    """One DBC signal as seen on one bus channel."""

    channel: int
    key: int
    message: str
    signal: str

    @property
    def label(self) -> str:
        return f"{self.signal} ({self.message}, CAN {self.channel})"


def bus_load_ref(channel: int) -> SignalRef:
    return SignalRef(channel, BUS_KEY, BUS_MESSAGE, BUS_LOAD_SIGNAL)
