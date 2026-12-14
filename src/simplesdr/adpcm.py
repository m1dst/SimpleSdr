"""IMA ADPCM decoder with OpenWebRX's "SYNC" framing (research R4).

Wire format (csdr AdpcmEncoder(sync=True)):
    "SYNC" <int16 LE stepIndex> <int16 LE predictor> <1001 data bytes> "SYNC" ...
Each data byte holds two samples, low nibble first. Frames are not aligned to websocket
messages, so the decoder is a byte-stream state machine.

OpenWebRX+ stereo (inferred from its JS decoder, unverified on air):
    "SYNC" <idxL> <predL> <idxR> <predR> then 1001 byte *pairs* (L byte, R byte).
Stereo output is downmixed to mono.
"""
from __future__ import annotations

import struct
from array import array

STEP_TABLE = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66,
    73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449,
    494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272,
    2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493,
    10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
)
INDEX_TABLE = (-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8)

SYNC_WORD = b"SYNC"
BYTES_PER_SYNC = 1001  # data units (bytes, or byte pairs in stereo) between sync headers


def _build_diff_table() -> list[list[int]]:
    """DIFF[step_index][nibble] -> signed difference, precomputed for speed."""
    table = []
    for step in STEP_TABLE:
        row = []
        for nibble in range(16):
            diff = step >> 3
            if nibble & 1:
                diff += step >> 2
            if nibble & 2:
                diff += step >> 1
            if nibble & 4:
                diff += step
            if nibble & 8:
                diff = -diff
            row.append(diff)
        table.append(row)
    return table


_DIFF = _build_diff_table()
_NEXT_INDEX = [[min(max(i + INDEX_TABLE[n], 0), 88) for n in range(16)] for i in range(89)]


class _Channel:
    __slots__ = ("index", "predictor")

    def __init__(self) -> None:
        self.index = 0
        self.predictor = 0

    def set(self, index: int, predictor: int) -> None:
        self.index = min(max(index, 0), 88)
        self.predictor = predictor

    def decode_byte(self, byte: int, out: list[int]) -> None:
        # C semantics: step from the *current* index, then update index.
        idx, pred = self.index, self.predictor
        for nibble in (byte & 0x0F, byte >> 4):
            pred += _DIFF[idx][nibble]
            if pred > 32767:
                pred = 32767
            elif pred < -32768:
                pred = -32768
            idx = _NEXT_INDEX[idx][nibble]
            out.append(pred)
        self.index, self.predictor = idx, pred


class SyncAdpcmDecoder:
    """Feed arbitrary chunks of the byte stream; get mono int16 samples back."""

    def __init__(self, stereo: bool = False) -> None:
        self.stereo = stereo
        self._header_len = 8 if stereo else 4
        self._unit = 2 if stereo else 1
        self._left = _Channel()
        self._right = _Channel()
        self._buf = bytearray()
        self._remaining = 0  # data units left before next sync; 0 = searching for sync
        self.resyncs = 0

    def feed(self, data: bytes) -> array:
        buf = self._buf
        buf += data
        out_l: list[int] = []
        out_r: list[int] = []
        pos = 0
        n = len(buf)
        while True:
            if self._remaining == 0:
                # Expect "SYNC" + header here; scan forward if we've lost alignment.
                if n - pos < 4 + self._header_len:
                    break
                if buf[pos:pos + 4] != SYNC_WORD:
                    found = buf.find(SYNC_WORD, pos + 1)
                    self.resyncs += 1
                    if found < 0:
                        pos = max(pos, n - 3)  # keep a possible partial "SYN"
                        break
                    pos = found
                    continue
                header = buf[pos + 4:pos + 4 + self._header_len]
                if self.stereo:
                    il, pl, ir, pr = struct.unpack("<hhhh", header)
                    self._left.set(il, pl)
                    self._right.set(ir, pr)
                else:
                    i, p = struct.unpack("<hh", header)
                    self._left.set(i, p)
                pos += 4 + self._header_len
                self._remaining = BYTES_PER_SYNC
            avail_units = (n - pos) // self._unit
            if avail_units == 0:
                break
            take = min(avail_units, self._remaining)
            if self.stereo:
                left, right = self._left, self._right
                for k in range(pos, pos + take * 2, 2):
                    left.decode_byte(buf[k], out_l)
                    right.decode_byte(buf[k + 1], out_r)
            else:
                left = self._left
                for k in range(pos, pos + take):
                    left.decode_byte(buf[k], out_l)
            pos += take * self._unit
            self._remaining -= take
        del buf[:pos]
        if self.stereo:
            return array("h", ((a + b) >> 1 for a, b in zip(out_l, out_r)))
        return array("h", out_l)


def pcm_from_raw(data: bytes, stereo: bool = False) -> array:
    """Uncompressed (audio_compression="none") frames: int16 LE, optionally interleaved stereo."""
    samples = array("h")
    usable = len(data) - (len(data) % 2)
    samples.frombytes(bytes(data[:usable]))
    if struct.pack("=h", 1) != struct.pack("<h", 1):
        samples.byteswap()
    if stereo:
        return array("h", ((samples[i] + samples[i + 1]) >> 1 for i in range(0, len(samples) - 1, 2)))
    return samples
