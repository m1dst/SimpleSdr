"""Demodulation modes: which produce audio, and the filter each needs (research R3).

Bandpass values follow OpenWebRX's own owrx/modes.py (upstream; OpenWebRX+ where only it has the mode).
"""
from __future__ import annotations

# mode -> (low_cut, high_cut) or None when OpenWebRX defines no bandpass for it.
BANDPASS: dict[str, tuple[int, int] | None] = {
    "nfm": (-4000, 4000),
    "wfm": (-75000, 75000),
    "am": (-4000, 4000),
    "sam": (-4000, 4000),
    "lsb": (-3000, -300),
    "usb": (300, 3000),
    "cw": (700, 900),
    "dmr": (-6250, 6250),
    "dstar": (-3250, 3250),
    "nxdn": (-3250, 3250),
    "ysf": (-6250, 6250),
    "p25": (-6250, 6250),
    "m17": (-6250, 6250),
    "freedv": (300, 3000),
    "drm": (-5000, 5000),
    "bcfm": None,
    "dab": None,
    "hdr": (-200000, 200000),
}

# Modes that only produce decoded data (text, spots, images), never listenable audio.
DATA_MODES = frozenset({
    "bpsk31", "bpsk63", "rtty170", "rtty450", "rtty85", "ft8", "ft4", "wspr", "jt65", "jt9", "fst4",
    "fst4w", "q65", "js8", "msk144", "packet", "pocsag", "adsb", "ism", "hfdl", "vdl2", "acars",
    "page", "sstv", "fax", "selcall", "eas", "zvei", "cwskimmer", "rtty", "navtex", "dsc", "ais",
    "iq", "tetra",
})

DEFAULT_BANDPASS = (-4000, 4000)

MODE_LABELS = {
    "nfm": "FM", "wfm": "WFM", "am": "AM", "sam": "SAM", "lsb": "LSB", "usb": "USB", "cw": "CW",
    "bcfm": "BCFM", "drm": "DRM", "dab": "DAB", "hdr": "HD Radio", "dmr": "DMR", "dstar": "D-Star",
    "nxdn": "NXDN", "ysf": "YSF", "p25": "P25", "m17": "M17", "freedv": "FreeDV",
}


def is_playable(mode: str) -> bool:
    return mode.lower() not in DATA_MODES


def bandpass(mode: str) -> tuple[int, int] | None:
    return BANDPASS.get(mode.lower(), DEFAULT_BANDPASS)


def label(mode: str) -> str:
    return MODE_LABELS.get(mode.lower(), mode.upper())


def dsp_params(mode: str, offset_freq: int) -> dict:
    """dspcontrol params; only keys OpenWebRX accepts (an unknown key drops the whole message)."""
    mode = mode.lower()
    params: dict = {"mod": mode, "offset_freq": int(offset_freq), "squelch_level": -150}
    bp = bandpass(mode)
    if bp is not None:
        params["low_cut"], params["high_cut"] = bp
    return params
