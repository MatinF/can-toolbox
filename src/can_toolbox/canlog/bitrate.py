"""Bus bitrates for the bus-load estimate (Qt-free, no NumPy: workspaces load it at start-up)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

NOMINAL_RANGE = (10_000, 1_000_000)   # bit/s, arbitration phase and classic CAN
DATA_RANGE = (10_000, 15_000_000)     # bit/s, CAN FD data phase


class BitrateError(ValueError):
    """A bitrate outside the ranges a CAN bus runs at."""


@dataclass(frozen=True)
class Bitrate:
    nominal: int              # bit/s
    data: int | None = None   # bit/s of the CAN FD data phase; None: frames with BRS get no load figure
    origin: str = "user"      # "user", or the name of the DBC file it came from

    def __post_init__(self) -> None:
        """BitrateError when nominal or data is outside its range (data must also be >= nominal)."""
        if isinstance(self.nominal, bool) or not isinstance(self.nominal, int) \
                or not NOMINAL_RANGE[0] <= self.nominal <= NOMINAL_RANGE[1]:
            raise BitrateError(f"The nominal bitrate must be {NOMINAL_RANGE[0]}-{NOMINAL_RANGE[1]} bit/s")
        if self.data is None:
            return
        if isinstance(self.data, bool) or not isinstance(self.data, int) \
                or not DATA_RANGE[0] <= self.data <= DATA_RANGE[1]:
            raise BitrateError(f"The data bitrate must be {DATA_RANGE[0]}-{DATA_RANGE[1]} bit/s")
        if self.data < self.nominal:
            raise BitrateError("The data bitrate must not be below the nominal bitrate")


@dataclass(frozen=True)
class DbcBitrate:
    scope: int                # the DBC's channel; 0 for a DBC on every channel
    path: str                 # file name, for the notes
    nominal: int | None
    data: int | None
    note: str = ""            # why a value was ignored, e.g. "Baudrate 500 is outside 10000-1000000 bit/s"


def resolve_bitrates(channels: Iterable[int], user: dict[int, Bitrate],
                     dbc: tuple[DbcBitrate, ...]) -> dict[int, Bitrate]:
    """Bitrate per channel: the user's, else a DBC assigned to that channel, else a DBC on every channel
    (earlier assignment first). A channel with none is left out — never guessed.

    A user bitrate without a data rate takes the data rate of the DBC for that channel (an empty cell means
    "the DBC's"), as long as it is not below the typed nominal rate.
    """
    resolved: dict[int, Bitrate] = {}
    for channel in channels:
        found = None
        if channel != 0:  # "no bus": only the user can name its bitrate, a DBC never does
            for scope in (channel, 0):
                found = _from_dbc(scope, dbc)
                if found is not None:
                    break
        typed = user.get(channel)
        if typed is None:
            if found is not None:
                resolved[channel] = found
        elif typed.data is None and found is not None and found.data is not None and found.data >= typed.nominal:
            resolved[channel] = Bitrate(typed.nominal, found.data, typed.origin)
        else:
            resolved[channel] = typed
    return resolved


def _from_dbc(scope: int, dbc: tuple[DbcBitrate, ...]) -> Bitrate | None:
    for item in dbc:
        if item.scope != scope or item.nominal is None:
            continue
        try:
            return Bitrate(item.nominal, item.data, item.path)
        except BitrateError:
            continue  # a value that does not fit with its partner: the next DBC may be usable
    return None
