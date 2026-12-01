"""Light identifiers shared by the engine and the GUI (no NumPy or Numba import)."""

from __future__ import annotations

from dataclasses import dataclass, replace

BUS_KEY = -1                     # SignalRef.key of the bus signals: no CAN identifier is negative
BUS_MESSAGE = "Bus"
BUS_LOAD_SIGNAL = "Bus load"
# SignalRef.channel of a signal that follows its message: no bus channel is negative.
AUTO_CHANNEL = -1


@dataclass(frozen=True)
class SignalRef:
    """One DBC signal: on one bus channel, or (``channel == AUTO_CHANNEL``) on whichever channel carries its message.

    A following ref is decoded on the lowest channel of the log where the DBC that decodes that channel describes
    the message (same ID and name); assigning the DBC to another channel moves it there.
    """

    channel: int
    key: int
    message: str
    signal: str

    @property
    def follows(self) -> bool:
        return self.channel == AUTO_CHANNEL

    def follow(self) -> SignalRef:
        """This signal on whichever channel carries its message; a bus signal stays on its channel."""
        return self if self.key == BUS_KEY or self.follows else replace(self, channel=AUTO_CHANNEL)

    @property
    def label(self) -> str:
        if self.follows:
            return f"{self.signal} ({self.message})"
        return f"{self.signal} ({self.message}, CAN {self.channel})"


def bus_load_ref(channel: int) -> SignalRef:
    return SignalRef(channel, BUS_KEY, BUS_MESSAGE, BUS_LOAD_SIGNAL)
