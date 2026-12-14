from pathlib import Path

import pytest

from simplesdr import modes
from simplesdr.config import Config, ConfigError


def test_defaults():
    c = Config.from_env({})
    assert c.owrx_url == "http://host.docker.internal:8073"
    assert c.ws_url == "ws://host.docker.internal:8073/ws/"
    assert c.status_url == "http://host.docker.internal:8073/status.json"
    assert c.owrx_data_dir == Path("/owrx/data")
    assert c.port == 8080 and c.audio_bitrate == "96k" and c.grace_seconds == 15


def test_https_with_prefix():
    c = Config.from_env({"OWRX_URL": "https://rx.example.com/sdr/"})
    assert c.ws_url == "wss://rx.example.com/sdr/ws/"
    assert c.status_url == "https://rx.example.com/sdr/status.json"


@pytest.mark.parametrize("env", [
    {"OWRX_URL": "ftp://x"},
    {"OWRX_URL": "nohost"},
    {"PORT": "0"},
    {"PORT": "abc"},
    {"AUDIO_BITRATE": "1000k"},
    {"GRACE_SECONDS": "-1"},
    {"LOG_LEVEL": "LOUD"},
])
def test_invalid(env):
    with pytest.raises(ConfigError):
        Config.from_env(env)


def test_magic_key_kept():
    assert Config.from_env({"OWRX_MAGIC_KEY": " k "}).owrx_magic_key == "k"


def test_modes():
    assert modes.is_playable("WFM")
    assert modes.is_playable("nfm")
    assert not modes.is_playable("ft8")
    assert not modes.is_playable("packet")
    assert modes.is_playable("someNewVoiceMode")
    assert modes.dsp_params("usb", 1234) == {
        "mod": "usb", "offset_freq": 1234, "squelch_level": -150, "low_cut": 300, "high_cut": 3000,
    }
    assert "low_cut" not in modes.dsp_params("bcfm", 0)
    assert modes.label("wfm") == "WFM"
