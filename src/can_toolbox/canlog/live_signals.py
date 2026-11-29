"""Signals of a running capture (Qt-free): a :class:`SignalSource` over a growing :class:`LiveView`.

A finished log decodes a message once, over all its frames. A capture grows, so this source decodes only the
newest part of it: ``window_ns`` back from the last frame, which is what the graph shows while it follows the
capture. The cost of a decode is the width of the window, not the length of the capture. After Stop the capture's
BLF is opened as a normal log and every signal is decoded over all of it.
"""

from __future__ import annotations

import numpy as np

from can_toolbox.canlog.refs import BUS_KEY, SignalRef
from can_toolbox.canlog.signals import CatalogEntry, SignalSeries, SignalSource, _build_series, decode_window
from can_toolbox.canlog.text import clean_comment

WINDOW_NS = 120 * 10**9  # decoded back from the newest frame


class LiveSignalSource(SignalSource):
    def __init__(self, view, bitrates: dict | None = None, window_ns: int = WINDOW_NS) -> None:
        super().__init__(view, bitrates)
        self.window_ns = int(window_ns)

    def catalog(self) -> list[CatalogEntry]:
        """The DBC messages seen on the bus so far, by channel and ID (no bus load: that needs the whole log)."""
        entries = []
        for stats in self.view.statistics():
            codec = self.view.database.codec(stats.key, stats.channel)
            if codec is None:
                continue
            entries.append(CatalogEntry(
                stats.channel, stats.key, codec.name, stats.count,
                tuple(signal.name for signal in codec.message.signals), clean_comment(codec.message.comment),
                tuple(clean_comment(signal.comment) for signal in codec.message.signals)))
        entries.sort(key=lambda entry: (entry.channel, entry.message.casefold(), entry.key))
        return entries

    def _bus_channels(self) -> list[int]:
        return []

    def has_signal(self, ref: SignalRef) -> bool:
        """The DBC describes ``ref``; it may not have been seen on the bus yet (its curve starts when it is)."""
        if ref.key == BUS_KEY:
            return False
        codec = self.view.database.codec(ref.key, ref.channel)
        return (codec is not None and codec.name == ref.message
                and ref.signal in {signal.name for signal in codec.message.signals})

    def newest_ns(self) -> int:
        times = self.view.frames.time_ns
        return int(times[-1]) if len(times) else 0

    def series_for(self, refs) -> dict[SignalRef, SignalSeries]:
        """A series (possibly empty) for each of ``refs`` that the DBC can decode, over the newest window."""
        end = self.newest_ns()
        found = decode_window(self.view, list(refs), end - self.window_ns, end)
        result = {}
        for ref in refs:
            if ref in found:
                result[ref] = found[ref]
                continue
            codec = self.view.database.codec(ref.key, ref.channel) if ref.key != BUS_KEY else None
            if codec is not None and codec.name == ref.message:
                result[ref] = _build_series(ref, codec, np.zeros(0), np.zeros(0))
        return result

    def series(self, ref: SignalRef) -> SignalSeries:
        found = self.series_for([ref])
        if ref not in found:
            raise KeyError(f"No DBC message {ref.message} for ID key {ref.key:#x} on CAN {ref.channel}")
        return found[ref]
