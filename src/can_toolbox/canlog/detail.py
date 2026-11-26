"""Everything about one frame, for the trace's Detail view (Qt-free)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SignalDetail:
    name: str
    physical: float | int | None
    raw: int | float | None
    unit: str
    label: str | None   # value-table name of the raw value
    comment: str        # DBC comment, cleaned (one paragraph)


@dataclass(frozen=True)
class FrameDetail:
    row: int                 # frame row of view.frames
    relative_s: float        # seconds from the view origin
    absolute: float | None   # epoch seconds; None when the log has no wall-clock start
    channel: int
    arbitration_id: int
    extended: bool
    name: str                # DBC message name, "" without one
    comment: str             # DBC message comment
    dlc: int
    length: int              # data bytes
    frame_type: str          # view.frame_type(flags)
    direction: str           # "Rx" or "Tx"
    fd: bool
    brs: bool
    esi: bool
    remote: bool
    error: bool
    data: bytes
    source: int              # view.source_of(row)
    signals: tuple[SignalDetail, ...]


def describe_frame(view, row: int) -> FrameDetail:
    """The detail of frame ``row``; signals decoded with ``database.decode_frame`` (as the trace does)."""
    from can_toolbox.canlog.database import decode_frame
    from can_toolbox.canlog.decode import frame_keys
    from can_toolbox.canlog.table import FLAG_BRS, FLAG_ERROR, FLAG_ESI, FLAG_EXTENDED, FLAG_FD, FLAG_REMOTE, FLAG_RX
    from can_toolbox.canlog.text import clean_comment
    from can_toolbox.canlog.view import frame_type

    row = int(row)
    frames = view.frames
    flags = int(frames.flags[row])
    channel = int(frames.channel[row])
    time_ns = int(frames.time_ns[row])
    data = frames.data(row)
    key = int(frame_keys(frames.take([row]))[0])
    codec = view.database.codec(key, channel) if key >= 0 else None
    signals: tuple[SignalDetail, ...] = ()
    comment = ""
    if codec is not None:
        message = codec.message
        comment = clean_comment(message.comment)
        found = []
        for value in decode_frame(codec, data):
            try:
                note = clean_comment(message.get_signal_by_name(value.name).comment)
            except KeyError:
                note = ""
            found.append(SignalDetail(value.name, value.physical, value.raw, value.unit, value.label, note))
        signals = tuple(found)
    start = frames.start_time
    return FrameDetail(
        row=row,
        relative_s=(time_ns - view.origin_ns) / 1e9,
        absolute=start + time_ns / 1e9 if start > 0 else None,
        channel=channel,
        arbitration_id=int(frames.arbitration_id[row]),
        extended=bool(flags & FLAG_EXTENDED),
        name=view.message_name(row),
        comment=comment,
        dlc=int(frames.dlc[row]),
        length=len(data),
        frame_type=frame_type(flags),
        direction="Rx" if flags & FLAG_RX else "Tx",
        fd=bool(flags & FLAG_FD),
        brs=bool(flags & FLAG_BRS),
        esi=bool(flags & FLAG_ESI),
        remote=bool(flags & FLAG_REMOTE),
        error=bool(flags & FLAG_ERROR),
        data=data,
        source=view.source_of(row),
        signals=signals,
    )
