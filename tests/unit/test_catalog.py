import json
import os
import time

from simplesdr.catalog import Bookmark, Catalog, Profile, build_view, choose_profile, parse_profiles
from simplesdr.status_probe import profiles_from_status
from tests.conftest import SETTINGS


def test_profiles_parsed_and_disabled_sdr_skipped():
    profiles = parse_profiles(SETTINGS)
    assert {p.id for p in profiles} == {"rtl|fm", "rtl|air"}
    fm = next(p for p in profiles if p.id == "rtl|fm")
    assert fm.name == "RTL FM Broadcast"


def test_coverage_margin():
    p = Profile("a|b", "x", 100_000_000, 2_000_000)
    assert p.low == 99_040_000 and p.high == 100_960_000
    assert p.covers(100_900_000)
    assert not p.covers(100_990_000)


def test_choose_profile_prefers_current_then_closest():
    a = Profile("s|a", "A", 100_000_000, 2_000_000)
    b = Profile("s|b", "B", 100_500_000, 2_000_000)
    assert choose_profile(100_400_000, [a, b], None) is b
    assert choose_profile(100_400_000, [a, b], "s|a") is a
    assert choose_profile(50_000_000, [a, b], None) is None


def test_bookmark_validation_and_stable_id():
    assert Bookmark.from_raw({"name": "", "frequency": 1, "modulation": "am"}) is None
    assert Bookmark.from_raw({"name": "x", "frequency": "abc", "modulation": "am"}) is None
    assert Bookmark.from_raw({"name": "x", "frequency": 5}) is None
    a = Bookmark.from_raw({"name": " Local ", "frequency": "98400000", "modulation": "WFM"})
    b = Bookmark.from_raw({"name": "Local", "frequency": 98400000, "modulation": "wfm"})
    assert a == b and len(a.id) == 12


def test_view_groups_and_reasons(data_dir):
    cat = Catalog(data_dir)
    bands, unassigned, index = build_view(cat.bookmarks, cat.profiles, "rtl|air")
    assert [b["profile"] for b in bands] == ["rtl|air", "rtl|fm"]  # current first
    assert bands[0]["current"] is True
    fm = bands[1]["bookmarks"]
    assert [x["name"] for x in fm] == ["Classic FM", "Local FM"]  # sorted by frequency
    air = {x["name"]: x for x in bands[0]["bookmarks"]}
    assert air["Packet"]["playable"] is False and air["Packet"]["unplayable_reason"] == "unsupported_mode"
    assert air["Tower"]["playable"] is True
    assert unassigned[0]["name"] == "Shortwave" and unassigned[0]["unplayable_reason"] == "not_covered"
    assert len(index) == 5  # invalid one skipped


def test_secrets_not_exposed(data_dir):
    cat = Catalog(data_dir)
    view = build_view(cat.bookmarks, cat.profiles, None)[:2]
    assert "secret" not in json.dumps(view)


def test_plus_bookmarks_d_merge(data_dir, etc_dir):
    cat = Catalog(data_dir, etc_dir)
    names = {b.name for b in cat.bookmarks}
    assert {"Plus Extra", "Region Air", "Local FM"} <= names


def test_reload_on_change(data_dir):
    cat = Catalog(data_dir)
    assert len(cat.bookmarks) == 5
    f = data_dir / "bookmarks.json"
    f.write_text(json.dumps([{"name": "Only", "frequency": 98100000, "modulation": "wfm"}]))
    future = time.time() + 5
    os.utime(f, (future, future))
    assert [b.name for b in cat.bookmarks] == ["Only"]


def test_missing_data_dir(tmp_path):
    cat = Catalog(tmp_path / "nope")
    assert not cat.has_data_dir
    assert cat.bookmarks == [] and cat.profiles == []


def test_profiles_from_status_fallback():
    status = {"sdrs": [{"name": "RTL", "profiles": [
        {"name": "FM Broadcast", "center_freq": 98000000, "sample_rate": 2400000},
        {"name": "Airband", "center_freq": 125000000, "sample_rate": 2400000},
    ]}]}
    ws = [{"id": "rtl|air", "name": "RTL Airband"}, {"id": "rtl|fm", "name": "RTL FM Broadcast"}]
    profiles = profiles_from_status(status, ws)
    assert {(p.id, p.center_freq) for p in profiles} == {("rtl|fm", 98000000), ("rtl|air", 125000000)}
