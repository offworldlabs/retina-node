"""Tests for the CPI re-cut tool. Run: python3 -m pytest tools/drone-dev -q"""

import json
import os
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cpi_cases as C  # noqa: E402

FS, CPI = 1000, 0.5   # 500 samples per frame keeps the files tiny
N = 500


def sample(k: int) -> bytes:
    """Sample k of the stream, 8 bytes, unique."""
    return k.to_bytes(8, "little")


def make_recording(tmp, frame_ids, t0=1_700_000_000_000):
    """frame_ids are positions in the stream; a missing id is a lost CPI."""
    rec = tmp / "rec"
    rec.mkdir()
    for i in frame_ids:
        (rec / f"{t0 + i * 500}.iq").write_bytes(b"".join(sample(i * N + j) for j in range(N)))
    (rec / "recording.json").write_text(json.dumps({"fs": FS, "cpi": CPI}))
    return rec, t0


def stream_of(path: Path):
    data = path.read_bytes()
    return [int.from_bytes(data[i:i + 8], "little") for i in range(0, len(data), 8)]


def recut(rec, out, *args):
    assert C.main(["recut", str(rec), str(out), *args]) == 0
    return sorted(out.glob("*.iq"), key=lambda p: int(p.stem))


def test_halving_splits_each_frame_in_two(tmp_path):
    rec, t0 = make_recording(tmp_path, range(4))
    files = recut(rec, tmp_path / "o", "--cpi", "0.25")
    assert [int(f.stem) - t0 for f in files] == [-250, 0, 250, 500, 750, 1000, 1250, 1500]
    joined = [s for f in files for s in stream_of(f)]
    assert joined == list(range(4 * N)), "the halves must rejoin into the original stream"
    assert all(f.stat().st_size == 250 * 8 for f in files)


def test_doubling_joins_pairs_and_drops_the_odd_one(tmp_path):
    rec, t0 = make_recording(tmp_path, range(5))
    files = recut(rec, tmp_path / "o", "--cpi", "1.0")
    assert [int(f.stem) - t0 for f in files] == [500, 1500]
    assert stream_of(files[0]) == list(range(0, 1000)) and stream_of(files[1]) == list(range(1000, 2000))


def test_overlap_same_length_every_quarter_second(tmp_path):
    rec, t0 = make_recording(tmp_path, range(3))
    files = recut(rec, tmp_path / "o", "--cpi", "0.5", "--stride", "0.25")
    assert [int(f.stem) - t0 for f in files] == [0, 250, 500, 750, 1000]
    assert stream_of(files[1]) == list(range(250, 750))      # spans frames 0 and 1
    assert stream_of(files[0]) == list(range(0, 500))        # the original frame, unchanged
    assert files[0].read_bytes() == (rec / f"{t0}.iq").read_bytes()


def test_windows_never_span_a_gap(tmp_path):
    rec, t0 = make_recording(tmp_path, [0, 1, 3, 4, 5])      # frame 2 was lost
    assert C.runs([t0 + i * 500 for i in [0, 1, 3, 4, 5]], CPI) == [(0, 2), (2, 5)]
    files = recut(rec, tmp_path / "o", "--cpi", "1.0")
    got = [stream_of(f) for f in files]
    assert got == [list(range(0, 1000)), list(range(1500, 2500))]   # 2500-3000 is the dropped odd frame
    files = recut(rec, tmp_path / "o2", "--cpi", "0.5", "--stride", "0.25")
    for f in files:
        s = stream_of(f)
        assert s == list(range(s[0], s[0] + 500)), "a window jumped across the gap"


def test_timestamp_jitter_is_not_a_gap(tmp_path):
    ts = [0, 480, 1010, 1500, 2100]          # each step within 25% of 500 ms
    assert C.runs(ts, CPI) == [(0, 5)]
    assert C.runs([0, 500, 1200], CPI) == [(0, 2), (2, 3)]   # 700 ms is a gap


def test_batches_cover_everything_exactly_once(tmp_path):
    rec, _ = make_recording(tmp_path, range(6))
    whole = recut(rec, tmp_path / "all", "--cpi", "0.125")
    assert C.main(["count", str(rec), "--cpi", "0.125"]) == 0
    names = []
    for skip in range(0, len(whole), 5):
        part = recut(rec, tmp_path / f"b{skip}", "--cpi", "0.125", "--skip", str(skip), "--max", "5")
        names += [p.name for p in part]
        for p in part:
            assert p.read_bytes() == (tmp_path / "all" / p.name).read_bytes()
    assert names == [p.name for p in whole] and len(whole) == 24


def test_a_short_frame_is_an_error_not_silence(tmp_path):
    rec, t0 = make_recording(tmp_path, range(2))
    (rec / f"{t0 + 500}.iq").write_bytes(b"\0" * 100)
    with pytest.raises(OSError):
        C.main(["recut", str(rec), str(tmp_path / "o"), "--cpi", "1.0"])
    assert not list((tmp_path / "o").glob("*")), "a partial window was left behind"


BASE = """
capture: {fs: 2000000, fc: 213000000}
process:
  data: {cpi: 0.5, buffer: 1.5}
  ambiguity: {delayMin: -10, delayMax: 400, dopplerMin: -1000, dopplerMax: 1000, dopplerWindow: hann}
  clutter: {enable: true, delayMin: -10, delayMax: 400}
  detection: {enable: true, pfa: 0.0001, nGuard: 2, nTrain: 6, minDelay: 1, minDoppler: 4, maxReportedDoppler: 1000, nCentroid: 3}
  iqCache: {enable: true, nCpi: 48}
"""


def test_config_changes_cpi_and_keeps_merge_width_in_hz(tmp_path):
    (tmp_path / "base.yml").write_text(BASE)
    assert C.main(["config", str(tmp_path / "base.yml"), str(tmp_path / "c.yml"), "--cpi", "1.0"]) == 0
    cfg = yaml.safe_load((tmp_path / "c.yml").read_text())
    assert cfg["process"]["data"]["cpi"] == 1.0
    assert cfg["process"]["detection"]["nCentroid"] == 6       # 3 rows of 2 Hz -> 6 rows of 1 Hz
    assert cfg["process"]["detection"]["minDoppler"] == 4      # already in Hz, untouched
    assert "iqCache" not in cfg["process"]
    assert cfg["capture"]["fc"] == 213000000
    cfg = yaml.safe_load(C.make_config(BASE, 0.125, None, None, True))
    assert cfg["process"]["detection"]["nCentroid"] == 1
    cfg = yaml.safe_load(C.make_config(BASE, 0.25, None, None, False))
    assert cfg["process"]["detection"]["nCentroid"] == 3


def test_config_window_options(tmp_path):
    cfg = yaml.safe_load(C.make_config(BASE, 0.5, 30, 200, True))
    p = cfg["process"]
    assert (p["ambiguity"]["delayMax"], p["clutter"]["delayMax"]) == (30, 30)
    assert (p["ambiguity"]["dopplerMin"], p["ambiguity"]["dopplerMax"], p["detection"]["maxReportedDoppler"]) == (-200, 200, 200)
