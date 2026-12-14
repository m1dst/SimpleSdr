"""Bookmarks and profiles from OpenWebRX's data files (research R1/R2, data-model.md)."""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from . import modes

log = logging.getLogger(__name__)

EDGE_MARGIN = 0.02  # fraction of samp_rate trimmed at each band edge (filter roll-off)


@dataclass(frozen=True)
class Profile:
    id: str  # "<sdr_id>|<profile_id>"
    name: str
    center_freq: int
    samp_rate: int

    @property
    def low(self) -> int:
        return int(self.center_freq - self.samp_rate / 2 + self.samp_rate * EDGE_MARGIN)

    @property
    def high(self) -> int:
        return int(self.center_freq + self.samp_rate / 2 - self.samp_rate * EDGE_MARGIN)

    def covers(self, frequency: int) -> bool:
        return self.low <= frequency <= self.high


@dataclass(frozen=True)
class Bookmark:
    id: str
    name: str
    frequency: int
    modulation: str

    @staticmethod
    def make_id(name: str, frequency: int, modulation: str) -> str:
        return hashlib.sha1(f"{name}|{frequency}|{modulation}".encode()).hexdigest()[:12]

    @classmethod
    def from_raw(cls, raw: object) -> "Bookmark | None":
        if not isinstance(raw, dict):
            return None
        name = str(raw.get("name") or "").strip()
        mod = str(raw.get("modulation") or "").strip().lower()
        try:
            freq = int(raw.get("frequency"))
        except (TypeError, ValueError):
            freq = 0
        if not name or freq <= 0 or not mod:
            log.warning("skipping invalid bookmark %r", raw)
            return None
        return cls(cls.make_id(name, freq, mod), name, freq, mod)


@dataclass
class ResolvedBookmark:
    bookmark: Bookmark
    profile: Profile | None
    playable: bool
    unplayable_reason: str | None

    def to_json(self) -> dict:
        b = self.bookmark
        return {
            "id": b.id,
            "name": b.name,
            "frequency": b.frequency,
            "modulation": b.modulation,
            "mode_label": modes.label(b.modulation),
            "playable": self.playable,
            "unplayable_reason": self.unplayable_reason,
        }


def choose_profile(frequency: int, profiles: Iterable[Profile], current: str | None) -> Profile | None:
    covering = [p for p in profiles if p.covers(frequency)]
    if not covering:
        return None
    for p in covering:
        if p.id == current:
            return p
    return min(covering, key=lambda p: (abs(p.center_freq - frequency), p.id))


def resolve(bm: Bookmark, profiles: list[Profile], current: str | None) -> ResolvedBookmark:
    profile = choose_profile(bm.frequency, profiles, current)
    if not modes.is_playable(bm.modulation):
        return ResolvedBookmark(bm, profile, False, "unsupported_mode")
    if profile is None:
        return ResolvedBookmark(bm, None, False, "not_covered")
    return ResolvedBookmark(bm, profile, True, None)


def parse_profiles(settings: dict) -> list[Profile]:
    """Profiles from OpenWebRX settings.json; only the `sdrs` subtree is looked at."""
    result: list[Profile] = []
    sdrs = settings.get("sdrs") if isinstance(settings, dict) else None
    if not isinstance(sdrs, dict):
        return result
    for sdr_id, sdr in sdrs.items():
        if not isinstance(sdr, dict) or sdr.get("enabled", True) is False:
            continue
        sdr_name = str(sdr.get("name") or sdr_id)
        profiles = sdr.get("profiles")
        if not isinstance(profiles, dict):
            continue
        for profile_id, prof in profiles.items():
            if not isinstance(prof, dict):
                continue
            try:
                center = int(prof["center_freq"])
                rate = int(prof["samp_rate"])
            except (KeyError, TypeError, ValueError):
                log.warning("profile %s|%s lacks center_freq/samp_rate; skipped", sdr_id, profile_id)
                continue
            name = f"{sdr_name} {prof.get('name') or profile_id}"
            result.append(Profile(f"{sdr_id}|{profile_id}", name, center, rate))
    return result


def merge_bookmarks(lists: Iterable[list]) -> list[Bookmark]:
    """Later lists override earlier ones on identical (name, frequency, modulation)."""
    merged: dict[str, Bookmark] = {}
    for raw_list in lists:
        if not isinstance(raw_list, list):
            continue
        for raw in raw_list:
            bm = Bookmark.from_raw(raw)
            if bm is not None:
                merged.pop(bm.id, None)
                merged[bm.id] = bm
    return list(merged.values())


@dataclass
class _FileCache:
    signature: tuple = ()
    profiles: list[Profile] = field(default_factory=list)
    bookmarks: list[Bookmark] = field(default_factory=list)


class Catalog:
    """Reads OpenWebRX files; reloads automatically when any of them changes."""

    def __init__(self, data_dir: Path, etc_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.etc_dir = Path(etc_dir) if etc_dir else None
        self._cache = _FileCache()

    # -- file discovery -------------------------------------------------------
    def _bookmark_files(self) -> list[Path]:
        files: list[Path] = []
        if self.etc_dir is not None:
            bd = self.etc_dir / "bookmarks.d"
            if bd.is_dir():
                # OpenWebRX+ order: bookmarks.d/*.json, then region/country subfolders.
                files += sorted(p for p in bd.glob("*.json") if p.is_file())
                files += sorted(p for p in bd.glob("*/*.json") if p.is_file())
        data_file = self.data_dir / "bookmarks.json"
        if data_file.is_file():
            files.append(data_file)
        elif self.etc_dir is not None and (self.etc_dir / "bookmarks.json").is_file():
            files.append(self.etc_dir / "bookmarks.json")
        return files

    @property
    def settings_file(self) -> Path:
        return self.data_dir / "settings.json"

    @property
    def has_data_dir(self) -> bool:
        return self.data_dir.is_dir() and (self.settings_file.is_file() or (self.data_dir / "bookmarks.json").is_file())

    def _signature(self, files: list[Path]) -> tuple:
        sig = []
        for p in files + [self.settings_file]:
            try:
                st = p.stat()
                sig.append((str(p), st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append((str(p), None, None))
        return tuple(sig)

    @staticmethod
    def _read_json(path: Path):
        try:
            with path.open("r", encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError) as exc:
            log.warning("cannot read %s: %s", path, exc)
            return None

    def reload_if_changed(self) -> None:
        files = self._bookmark_files()
        sig = self._signature(files)
        if sig == self._cache.signature:
            return
        settings = self._read_json(self.settings_file) if self.settings_file.is_file() else None
        profiles = parse_profiles(settings or {})
        bookmarks = merge_bookmarks(self._read_json(f) for f in files)
        self._cache = _FileCache(sig, profiles, bookmarks)
        log.info("loaded %d bookmarks, %d profiles from %s", len(bookmarks), len(profiles), self.data_dir)

    @property
    def profiles(self) -> list[Profile]:
        self.reload_if_changed()
        return list(self._cache.profiles)

    @property
    def bookmarks(self) -> list[Bookmark]:
        self.reload_if_changed()
        return list(self._cache.bookmarks)


def build_view(
    bookmarks: list[Bookmark], profiles: list[Profile], current_profile: str | None
) -> tuple[list[dict], list[dict], dict[str, ResolvedBookmark]]:
    """Group bookmarks by band for api/bookmarks. Returns (bands, unassigned, index by id)."""
    index: dict[str, ResolvedBookmark] = {}
    by_profile: dict[str, list[ResolvedBookmark]] = {}
    unassigned: list[ResolvedBookmark] = []
    for bm in bookmarks:
        r = resolve(bm, profiles, current_profile)
        index[bm.id] = r
        if r.profile is None:
            unassigned.append(r)
        else:
            by_profile.setdefault(r.profile.id, []).append(r)

    ordered = sorted(
        (p for p in profiles if p.id in by_profile),
        key=lambda p: (p.id != current_profile, p.name.lower()),
    )
    bands = [
        {
            "profile": p.id,
            "name": p.name,
            "center_freq": p.center_freq,
            "samp_rate": p.samp_rate,
            "current": p.id == current_profile,
            "bookmarks": [r.to_json() for r in sorted(by_profile[p.id], key=lambda r: r.bookmark.frequency)],
        }
        for p in ordered
    ]
    unassigned_json = [r.to_json() for r in sorted(unassigned, key=lambda r: r.bookmark.frequency)]
    return bands, unassigned_json, index
