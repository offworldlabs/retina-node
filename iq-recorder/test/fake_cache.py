"""A stand-in for blah2's IQ cache writer, for tests.

Builds a file with the layout in blah2-arm src/data/IqShmLayout.h (version 1)
and writes frames into it the way IqCache.cpp does: samples first, then the slot
entry, then nWritten. It is checked against the vendored reader, which mirrors
the C++ layout, in test_iq_recorder.py::test_fake_cache_matches_the_reader.
"""

from __future__ import annotations

import mmap
import os
import struct

PAGE = 4096
CONFIG_CAPACITY = 64 * 1024
TUNING_CAPACITY = 4096
TUNING_BYTES = 64
HEADER = struct.Struct("<8sIIQdIIIIQQQQQQQQQQ128s")
UNWRITTEN = 0xFFFFFFFFFFFFFFFF


def _align(n: int) -> int:
    return (n + PAGE - 1) // PAGE * PAGE


class FakeCache:
    def __init__(self, path: str, n_slots: int = 8, n_samples: int = 1000, fs: int = 2000000, cpi: float = 0.5,
                 run_id: int = 7, config_text: str = "capture:\n  fs: 2000000\n", image_tag: str = "blah2:test"):
        self.path, self.n_slots, self.n_samples = path, n_slots, n_samples
        self.slot_table = PAGE
        self.config_off = self.slot_table + _align(n_slots * 16)
        self.tuning_off = self.config_off + CONFIG_CAPACITY
        self.slots_off = self.tuning_off + _align(TUNING_CAPACITY * TUNING_BYTES)
        self.stride = _align(n_samples * 8)
        total = self.slots_off + n_slots * self.stride
        cfg = config_text.encode()
        with open(path, "wb") as f:
            f.truncate(total)
        self._fd = os.open(path, os.O_RDWR)
        self.mm = mmap.mmap(self._fd, total)
        for slot in range(n_slots):
            struct.pack_into("<QQ", self.mm, self.slot_table + slot * 16, UNWRITTEN, 0)
        self.mm[self.config_off:self.config_off + len(cfg)] = cfg
        # tuning entry 0: the config tuning
        struct.pack_into("<QBB2xIqiiiII4xdQ", self.mm, self.tuning_off, 1000, 0, 0, 503000000, 0, 40, 40, 4, 0, 0, 0.0, 0)
        HEADER.pack_into(self.mm, 0, b"BLAH2IQ\x00", 1, fs, run_id, cpi, n_samples, n_slots, TUNING_CAPACITY,
                         TUNING_BYTES, self.stride, self.slot_table, self.config_off, len(cfg), self.tuning_off,
                         self.slots_off, total, 0, 1, 0, image_tag.encode())
        self.n_written = 0

    @staticmethod
    def pattern(cpi_id: int, n_samples: int) -> bytes:
        return bytes((cpi_id * 31 + i) % 251 for i in range(n_samples * 8))

    def write_frame(self, timestamp: int | None = None) -> int:
        cpi_id = self.n_written
        slot = cpi_id % self.n_slots
        start = self.slots_off + slot * self.stride
        self.mm[start:start + self.n_samples * 8] = self.pattern(cpi_id, self.n_samples)
        struct.pack_into("<QQ", self.mm, self.slot_table + slot * 16, cpi_id,
                         timestamp if timestamp is not None else 1_700_000_000_000 + cpi_id * 500)
        self.n_written += 1
        struct.pack_into("<Q", self.mm, 104, self.n_written)
        return cpi_id

    def close(self) -> None:
        self.mm.close()
        os.close(self._fd)
