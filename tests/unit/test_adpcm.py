import random
import struct
from array import array

from simplesdr.adpcm import SyncAdpcmDecoder, pcm_from_raw
from tests.conftest import SyncAdpcmEncoder, tone


def _rel_error(a, b) -> float:
    n = min(len(a), len(b))
    err = sum((a[i] - b[i]) ** 2 for i in range(n))
    ref = sum(b[i] ** 2 for i in range(n)) or 1
    return (err / ref) ** 0.5


WARMUP = 600  # ADPCM starts at the smallest step size and needs a few ms to adapt


def test_round_trip_tone():
    src = tone(12000, 12000)
    enc = SyncAdpcmEncoder()
    data = enc.encode(src)
    out = SyncAdpcmDecoder().feed(data)
    assert list(out) == enc.recon  # bit-exact with the reference codec
    assert _rel_error(out[WARMUP:], src[WARMUP:]) < 0.02


def test_sync_headers_every_1001_bytes():
    data = SyncAdpcmEncoder().encode(tone(4004, 12000))
    assert data[:4] == b"SYNC"
    assert data[8 + 1001:8 + 1001 + 4] == b"SYNC"


def test_random_split_boundaries():
    src = tone(20000, 48000, freq=1000)
    data = SyncAdpcmEncoder().encode(src)
    rng = random.Random(1)
    dec = SyncAdpcmDecoder()
    out = array("h")
    pos = 0
    while pos < len(data):
        step = rng.randint(1, 700)
        out.extend(dec.feed(data[pos:pos + step]))
        pos += step
    assert list(out) == list(SyncAdpcmDecoder().feed(data))
    assert len(out) == len(src)


def test_garbage_before_sync_is_skipped():
    src = tone(6000, 12000)
    data = SyncAdpcmEncoder().encode(src)
    dec = SyncAdpcmDecoder()
    out = dec.feed(b"\x01\x02garbageSY" + data)
    assert len(out) == len(src)
    assert dec.resyncs >= 1
    assert _rel_error(out[WARMUP:], src[WARMUP:]) < 0.02


def test_join_mid_stream_waits_for_next_sync():
    src = tone(8008, 12000)
    data = SyncAdpcmEncoder().encode(src)
    out = SyncAdpcmDecoder().feed(data[500:])  # starts inside the first block
    assert len(out) == len(src) - 2002
    assert _rel_error(out, src[2002:]) < 0.02  # state restored from SYNC header


def test_stereo_downmix():
    left = tone(4004, 48000, freq=500)
    right = tone(4004, 48000, freq=500)
    data = SyncAdpcmEncoder(stereo=True).encode(left, right)
    assert data[:4] == b"SYNC"
    dec = SyncAdpcmDecoder(stereo=True)
    out = array("h")
    for i in range(0, len(data), 333):
        out.extend(dec.feed(data[i:i + 333]))
    assert len(out) == len(left)
    assert _rel_error(out[WARMUP:], left[WARMUP:]) < 0.03


def test_raw_pcm():
    samples = [1, -2, 300, -32768]
    data = struct.pack("<4h", *samples)
    assert list(pcm_from_raw(data + b"\x00")) == samples
    assert list(pcm_from_raw(data, stereo=True)) == [(1 - 2) >> 1, (300 - 32768) >> 1]
