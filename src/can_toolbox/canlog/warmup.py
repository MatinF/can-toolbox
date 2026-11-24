"""Compile the Numba kernels ahead of the first log (Qt-free).

A frozen executable has no on-disk Numba cache, so the first BLF read and the
first decoded signal would each pay the compilation. Running the kernels once
on tiny synthetic input, with the argument types real logs use, moves that cost
off the first open. Numba serializes compilation, so a log opened while this
runs only waits for what is left.
"""

from __future__ import annotations

import struct


def warm_up() -> None:
    import numpy as np

    from can_toolbox.canlog import blf, decode

    # One CAN message object (header version 1, nanosecond timestamps) on channel 1.
    body = struct.pack("<HBBL8s", 1, 0, 8, 0x123, bytes(range(8)))
    header = struct.pack("<LHHQ", 2, 0, 0, 1000)
    size = 16 + len(header) + len(body)
    data = struct.pack("<4sHHLL", b"LOBJ", 16 + len(header), 1, size, 1) + header + body
    buffer = np.frombuffer(data, np.uint8)
    skipped = np.zeros(blf._TYPE_SLOTS, np.int64)
    table, _ = blf._scan_buffer(buffer, 0.0, skipped, "warm-up")
    matrix = table.payload_matrix(np.arange(len(table)), 8)
    decode._extract_raw(matrix, 0, 8, False)
    decode._extract_raw(matrix, 7, 8, True)
