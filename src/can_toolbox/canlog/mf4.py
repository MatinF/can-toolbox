"""Read an ASAM MDF4 bus logging file column by column.

Equivalent to python-can's ``MF4Reader`` followed by ``reader.frames_from_messages`` (the engine stays
equivalent to python-can), but asammdf's arrays are turned into table columns directly, without one ``Message``
per frame. The float arithmetic of the time stamps is the same on purpose: the same file must give the same
nanoseconds.

Frames of different channel groups are merged by time with a stable sort in group order (python-can merges the
groups with ``heapq.merge``, which agrees whenever every group's time stamps do not decrease; a group that does not is
sorted here, while python-can leaves it as it is). Bus objects that
are not CAN frames are counted and reported, never dropped silently.
"""

from __future__ import annotations

import functools
from pathlib import Path

import numpy as np

from can_toolbox.canlog.blf import CancelCallback, ProgressCallback, ReadCancelled
from can_toolbox.canlog.table import (
    FLAG_BRS,
    FLAG_ERROR,
    FLAG_ESI,
    FLAG_EXTENDED,
    FLAG_FD,
    FLAG_REMOTE,
    FLAG_RX,
    FrameTable,
)

# Records asked of asammdf per call; a chunk is turned into columns before the next is read.
CHUNK_RECORDS = 200_000

_KINDS = ("CAN_DataFrame", "CAN_ErrorFrame", "CAN_RemoteFrame")


def read_mf4(
    path: Path,
    progress: ProgressCallback | None = None,
    cancel: CancelCallback | None = None,
) -> tuple[FrameTable, tuple[str, ...]]:
    """Every CAN data, error and remote frame of an MDF4 bus logging file, column by column (no per-frame objects).

    Equivalent to python-can's MF4Reader + frames_from_messages; returns the table and warnings."""
    from asammdf import MDF, Source

    path = Path(path)
    mdf = MDF(str(path))
    try:
        start = mdf.header.start_time.timestamp()
        wanted: list[tuple[int, str]] = []
        skipped: dict[str, int] = {}
        for index, group in enumerate(mdf.groups):
            channel_group = group.channel_group
            if not channel_group.flags & _bus_event_flag():
                continue
            records = int(channel_group.cycles_nr)
            if records == 0:
                continue
            source = channel_group.acq_source
            if source is None or not source.source_type & Source.SOURCE_BUS:
                label = "bus events without a bus source"
                skipped[label] = skipped.get(label, 0) + records
                continue
            names = [channel.name for channel in group.channels]
            kind = next((name for name in _KINDS if name in names), None)
            if source.bus_type == Source.BUS_TYPE_CAN and kind is not None:
                wanted.append((index, kind))
            else:
                label = kind or _group_label(group, source)
                skipped[label] = skipped.get(label, 0) + records
        total = max(sum(int(mdf.groups[index].channel_group.cycles_nr) for index, _ in wanted), 1)
        done = 0
        parts: list[_Columns] = []
        for index, kind in wanted:
            columns = _Columns()
            records = int(mdf.groups[index].channel_group.cycles_nr)
            for offset in range(0, records, CHUNK_RECORDS):
                if cancel is not None and cancel():
                    raise ReadCancelled(f"Reading cancelled: {path}")
                signal = mdf.get(kind, index, record_offset=offset, record_count=CHUNK_RECORDS, raw=False)
                columns.add(_chunk(kind, signal, start))
                done += len(signal.timestamps)
                if progress is not None:
                    progress(min(done, total), total)
            parts.append(columns)
    finally:
        mdf.close()
    warnings = []
    if skipped:
        listed = ", ".join(f"{count} {name}" for name, count in sorted(skipped.items()))
        warnings.append(f"Skipped non-CAN objects: {listed}")
    if not wanted:
        warnings.append("No CAN bus logging in this MF4")
    table = _table([columns.join() for columns in parts])
    if progress is not None:
        progress(total, total)
    return table, tuple(warnings)


def _bus_event_flag() -> int:
    from asammdf.blocks.v4_constants import FLAG_CG_BUS_EVENT

    return FLAG_CG_BUS_EVENT


def _group_label(group, source) -> str:
    """The name a group that is not CAN is counted under (its frame channel, else the bus type)."""
    for channel in group.channels:
        name = str(channel.name)
        if "." not in name and name not in ("time", "t"):
            return name
    return f"bus type {source.bus_type}"


class _Columns:
    """The chunks of one channel group, joined once the group is read."""

    def __init__(self) -> None:
        self.chunks: list[dict] = []

    def add(self, chunk: dict) -> None:
        self.chunks.append(chunk)

    def join(self) -> dict:
        if len(self.chunks) == 1:
            return self.chunks[0]
        keys = ("seconds", "id", "channel", "dlc", "flags", "length", "payload")
        return {key: np.concatenate([chunk[key] for chunk in self.chunks]) for key in keys}


def _field(samples: np.ndarray, kind: str, name: str) -> np.ndarray | None:
    full = f"{kind}.{name}"
    return samples[full] if full in (samples.dtype.names or ()) else None


def _required(samples: np.ndarray, kind: str, name: str) -> np.ndarray:
    """A column python-can cannot do without: a file lacking it is an error, never frames of zeros."""
    column = _field(samples, kind, name)
    if column is None:
        raise ValueError(f"The MF4 {kind} group has no {name} column")
    return column


def _chunk(kind: str, signal, start: float) -> dict:
    """The columns of one chunk of a CAN_DataFrame, CAN_ErrorFrame or CAN_RemoteFrame group."""
    samples = signal.samples
    count = len(signal.timestamps)
    seconds = np.asarray(signal.timestamps, np.float64) + start

    def flag(name: str, default: bool) -> np.ndarray:
        column = _field(samples, kind, name)
        return np.full(count, default, bool) if column is None else column.astype(bool)

    ids = _required(samples, kind, "ID") if kind != "CAN_ErrorFrame" else _field(samples, kind, "ID")
    ident = np.zeros(count, np.uint32) if ids is None else (ids.astype(np.int64) & 0x1FFFFFFF).astype(np.uint32)
    bus = _field(samples, kind, "BusChannel")
    channel = np.zeros(count, np.int64) if bus is None else bus.astype(np.int64) + 1
    direction = _field(samples, kind, "Dir")
    if direction is None:
        rx = np.ones(count, bool)
    elif direction.dtype.kind == "S":
        rx = direction == b"Rx"
    else:
        rx = direction.astype(np.int64) == 0
    flags = np.where(flag("IDE", True), FLAG_EXTENDED, 0).astype(np.uint8)
    flags |= np.where(rx, FLAG_RX, 0).astype(np.uint8)
    if kind == "CAN_RemoteFrame":
        flags |= FLAG_REMOTE
        dlc = _required(samples, kind, "DLC").astype(np.int64)
        return _columns(seconds, ident, channel, dlc, flags, np.zeros(count, np.int64), np.empty(0, np.uint8))
    fd = flag("EDL", False)
    flags |= np.where(fd, FLAG_FD, 0).astype(np.uint8)
    flags |= np.where(flag("BRS", False), FLAG_BRS, 0).astype(np.uint8)
    flags |= np.where(flag("ESI", False), FLAG_ESI, 0).astype(np.uint8)
    if kind == "CAN_ErrorFrame":
        flags |= FLAG_ERROR
        remote = flag("RTR", False)
        flags |= np.where(remote, FLAG_REMOTE, 0).astype(np.uint8)
    if kind == "CAN_DataFrame":
        lengths_column = _required(samples, kind, "DataLength")
        data_column = _required(samples, kind, "DataBytes")
    else:  # an error frame has data only when it has both columns
        lengths_column = _field(samples, kind, "DataLength")
        data_column = _field(samples, kind, "DataBytes")
    if lengths_column is None or data_column is None:
        length = np.zeros(count, np.int64)
        payload = np.empty(0, np.uint8)
    else:
        if kind == "CAN_ErrorFrame":
            # python-can's Message drops the data of a remote frame, an error frame flagged RTR included.
            lengths_column = np.where(remote, 0, lengths_column)
        length, payload = _payload(data_column, lengths_column)
    dlc = np.where(fd, _dlc_of_length()[np.minimum(length, 64)], length)
    return _columns(seconds, ident, channel, dlc, flags, length, payload)


@functools.cache
def _dlc_of_length() -> np.ndarray:
    """The DLC code of a CAN FD payload of 0..64 bytes, as python-can's ``len2dlc`` gives it."""
    from can.util import len2dlc

    return np.array([len2dlc(length) for length in range(65)], np.int64)


def _columns(seconds, ident, channel, dlc, flags, length, payload) -> dict:
    return {
        "seconds": seconds,
        "id": ident,
        "channel": channel,
        "dlc": dlc,
        "flags": flags,
        "length": length,
        "payload": payload,
    }


def _payload(data: np.ndarray, lengths: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``(real lengths, concatenated payload)``: the first ``DataLength`` bytes of each row of ``DataBytes``."""
    lengths = lengths.astype(np.int64)
    if data.dtype != object and data.ndim == 2:
        width = data.shape[1]
        real = np.minimum(lengths, width)
        mask = np.arange(width)[None, :] < real[:, None]
        return real, np.ascontiguousarray(data, np.uint8)[mask]
    # Variable-length byte strings (VLSD): join per chunk, still without a Message per frame.
    chunks = []
    real = np.empty(len(lengths), np.int64)
    for number, (row, size) in enumerate(zip(data, lengths)):
        piece = bytes(row)[: int(size)]
        chunks.append(piece)
        real[number] = len(piece)
    return real, np.frombuffer(b"".join(chunks), np.uint8).copy()


def _table(parts: list[dict]) -> FrameTable:
    """The table of every group, merged by time (stable, in group order)."""
    if not parts:
        return FrameTable.empty()
    keys = ("seconds", "id", "channel", "dlc", "flags", "length")
    merged = {key: np.concatenate([part[key] for part in parts]) for key in keys}
    seconds = merged["seconds"]
    offsets = np.zeros(len(seconds) + 1, np.int64)
    np.cumsum(merged["length"], out=offsets[1:])
    origin = float(seconds.min()) if len(seconds) else 0.0
    table = FrameTable(
        time_ns=np.rint((seconds - origin) * 1e9).astype(np.int64),
        arbitration_id=merged["id"].astype(np.uint32),
        channel=merged["channel"].astype(np.uint16),
        dlc=merged["dlc"].astype(np.uint8),
        flags=merged["flags"].astype(np.uint8),
        offsets=offsets,
        payload=np.ascontiguousarray(np.concatenate([part["payload"] for part in parts]), np.uint8),
        start_time=origin,
    )
    return table if len(parts) == 1 else table.take(np.argsort(seconds, kind="stable"))
