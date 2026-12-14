"""Shared fixtures: sample OpenWebRX data dirs and the fake OpenWebRX receiver.

The fake receiver and the ADPCM encoder live in simplesdr.demo (the demo mode uses them too).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from simplesdr.demo import FakeReceiver, SyncAdpcmEncoder, tone  # noqa: F401  (re-exported for tests)


@pytest.fixture
def adpcm_encoder():
    return SyncAdpcmEncoder


# ---------------------------------------------------------------------------
# Sample OpenWebRX data
# ---------------------------------------------------------------------------

SETTINGS = {
    "receiver_name": "Test",
    "aprs_password": "secret-not-for-browser",
    "sdrs": {
        "rtl": {
            "name": "RTL",
            "type": "rtl_sdr",
            "profiles": {
                "fm": {"name": "FM Broadcast", "center_freq": 98000000, "samp_rate": 2400000, "start_mod": "wfm"},
                "air": {"name": "Airband", "center_freq": 125000000, "samp_rate": 2400000, "start_mod": "am"},
            },
        },
        "off": {
            "name": "Disabled",
            "enabled": False,
            "profiles": {"x": {"name": "X", "center_freq": 10000000, "samp_rate": 2400000}},
        },
    },
}

BOOKMARKS = [
    {"name": "Local FM", "frequency": 98400000, "modulation": "wfm"},
    {"name": "Classic FM", "frequency": 97100000, "modulation": "wfm"},
    {"name": "Tower", "frequency": 124500000, "modulation": "am"},
    {"name": "Packet", "frequency": 124800000, "modulation": "packet"},
    {"name": "Shortwave", "frequency": 10000000, "modulation": "am"},
    {"name": "", "frequency": 1, "modulation": "am"},
]


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    (d / "settings.json").write_text(json.dumps(SETTINGS))
    (d / "bookmarks.json").write_text(json.dumps(BOOKMARKS))
    return d


@pytest.fixture
def etc_dir(tmp_path: Path) -> Path:
    d = tmp_path / "etc"
    (d / "bookmarks.d" / "r1").mkdir(parents=True)
    (d / "bookmarks.d" / "common.json").write_text(json.dumps([
        {"name": "Plus Extra", "frequency": 98800000, "modulation": "wfm"},
    ]))
    (d / "bookmarks.d" / "r1" / "region.json").write_text(json.dumps([
        {"name": "Region Air", "frequency": 125500000, "modulation": "am"},
    ]))
    return d


# ---------------------------------------------------------------------------
# Fake OpenWebRX (simplesdr.demo.FakeReceiver) with the test settings
# ---------------------------------------------------------------------------

# What the receiver itself reports for the current band (used by the no-data-dir fallback test).
LIVE_BOOKMARKS = [{"name": "Live FM", "frequency": 98400000, "modulation": "wfm"}]


@pytest.fixture
async def fake_receiver(aiohttp_server):
    rx = FakeReceiver(SETTINGS, LIVE_BOOKMARKS, profile="rtl|fm")
    server = await aiohttp_server(rx.make_app())
    rx.url = str(server.make_url("")).rstrip("/")
    yield rx
    await rx.drop_all()


@pytest.fixture
def encoder_path() -> str:
    """lame or ffmpeg, whichever is installed (SIMPLESDR_TEST_ENCODER forces one)."""
    import os
    forced = os.environ.get("SIMPLESDR_TEST_ENCODER")
    path = shutil.which(forced) if forced else (shutil.which("lame") or shutil.which("ffmpeg"))
    if not path:
        pytest.skip("neither lame nor ffmpeg installed")
    return path
