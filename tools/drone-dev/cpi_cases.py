#!/usr/bin/env python3
"""Re-cut a raw IQ recording to another CPI length, for offline replay. Standard library only.

A recording (made by iq-recorder) is one file per CPI, named <timestamp ms>.iq,
each fs x cpi samples of 8 bytes (int16 ref I, ref Q, surv I, surv Q). CPIs are
cut back to back from one sample stream, so consecutive files join into the
original stream. This tool slides a new window over that stream:

  length = the new CPI, stride = how far apart windows start (default: length).
  stride < length gives overlapping CPIs, which blah2 itself cannot do live.

Windows never span a gap (lost CPIs, a blah2 restart). Each window is written as
a frame blah2_replay accepts, named by the time its last sample was captured.

Subcommands: count, recut (optionally one batch of windows), config.
See docs/drone-dev-build.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

BYTES_PER_SAMPLE = 8
GAP_TOLERANCE = 0.25  # consecutive CPIs must be within 25% of one CPI apart in time


def frame_files(rec_dir: str) -> list[tuple[int, str]]:
    out = []
    for name in os.listdir(rec_dir):
        if name.endswith(".iq") and name[:-3].isdigit():
            out.append((int(name[:-3]), os.path.join(rec_dir, name)))
    return sorted(out)


def recording_info(rec_dir: str) -> tuple[int, float]:
    with open(os.path.join(rec_dir, "recording.json")) as f:
        info = json.load(f)
    return int(info["fs"]), float(info["cpi"])


def runs(timestamps: list[int], cpi_in: float) -> list[tuple[int, int]]:
    """Split frame indices into contiguous runs: [(first, last_exclusive), ...]."""
    out, start = [], 0
    step = cpi_in * 1000
    for i in range(1, len(timestamps)):
        if abs((timestamps[i] - timestamps[i - 1]) - step) > GAP_TOLERANCE * step:
            out.append((start, i))
            start = i
    if timestamps:
        out.append((start, len(timestamps)))
    return out


def plan_windows(timestamps: list[int], fs: int, cpi_in: float, cpi_out: float, stride: float | None = None
                 ) -> list[tuple[int, int, int]]:
    """Every output window as (first frame index of its run, start sample within the run, timestamp ms)."""
    n_in, n_out = round(fs * cpi_in), round(fs * cpi_out)
    n_stride = round(fs * (stride if stride else cpi_out))
    if n_out < 1 or n_stride < 1:
        raise ValueError("CPI and stride must be at least one sample")
    windows = []
    for first, last in runs(timestamps, cpi_in):
        total = (last - first) * n_in
        start = 0
        while start + n_out <= total:
            # frame `first` ends at timestamps[first]; sample index e ends (e - n_in)/fs later
            ts = timestamps[first] + round((start + n_out - n_in) * 1000 / fs)
            windows.append((first, start, ts))
            start += n_stride
    return windows


def write_windows(files: list[tuple[int, str]], windows: list[tuple[int, int, int]], n_in: int, n_out: int,
                  out_dir: str) -> int:
    os.makedirs(out_dir, exist_ok=True)
    for first, start, ts in windows:
        need = n_out * BYTES_PER_SAMPLE
        idx, offset = first + start // n_in, (start % n_in) * BYTES_PER_SAMPLE
        tmp = os.path.join(out_dir, f"{ts}.iq.tmp")
        try:
            with open(tmp, "wb") as out:
                while need:
                    want = min(need, n_in * BYTES_PER_SAMPLE - offset)
                    with open(files[idx][1], "rb") as src:
                        src.seek(offset)
                        chunk = src.read(want)
                    if len(chunk) != want:
                        raise OSError(f"{files[idx][1]} is shorter than a CPI")
                    out.write(chunk)
                    need -= want
                    idx, offset = idx + 1, 0
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)  # never leave a partial window that looks like a good one
            raise
        os.replace(tmp, os.path.join(out_dir, f"{ts}.iq"))
    return len(windows)


def make_config(base_text: str, cpi: float, delay_max: int | None, doppler: int | None, keep_hz: bool) -> str:
    """The node's own config with the CPI (and optionally the window) changed, for blah2_replay."""
    import yaml  # only this subcommand needs it; the image has it

    cfg = yaml.safe_load(base_text)
    proc = cfg["process"]
    old_cpi = float(proc["data"]["cpi"])
    proc["data"]["cpi"] = cpi
    if keep_hz and "nCentroid" in proc.get("detection", {}):
        # nCentroid is counted in Doppler rows; keep its width in Hz the same
        proc["detection"]["nCentroid"] = max(1, round(proc["detection"]["nCentroid"] * cpi / old_cpi))
    if delay_max is not None:
        proc["ambiguity"]["delayMax"] = delay_max
        proc["clutter"]["delayMax"] = delay_max
    if doppler is not None:
        proc["ambiguity"]["dopplerMin"], proc["ambiguity"]["dopplerMax"] = -doppler, doppler
        if "maxReportedDoppler" in proc.get("detection", {}):
            proc["detection"]["maxReportedDoppler"] = min(proc["detection"]["maxReportedDoppler"], doppler)
    proc.pop("iqCache", None)  # replay must never create a cache
    return yaml.safe_dump(cfg, sort_keys=False)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("count", "recut"):
        p = sub.add_parser(name)
        p.add_argument("rec_dir")
        if name == "recut":
            p.add_argument("out_dir")
        p.add_argument("--cpi", type=float, required=True, help="new CPI length in seconds")
        p.add_argument("--stride", type=float, help="seconds between window starts (default: the CPI)")
        if name == "recut":
            p.add_argument("--skip", type=int, default=0, help="windows to skip (for batches)")
            p.add_argument("--max", type=int, help="windows to write (for batches)")
    p = sub.add_parser("config")
    p.add_argument("base")
    p.add_argument("out")
    p.add_argument("--cpi", type=float, required=True)
    p.add_argument("--delay-max", type=int)
    p.add_argument("--doppler", type=int, help="Doppler span, +/- Hz")
    p.add_argument("--no-keep-hz", action="store_true", help="leave nCentroid in rows rather than scaling it")
    a = ap.parse_args(argv)

    if a.cmd == "config":
        with open(a.base) as f:
            text = make_config(f.read(), a.cpi, a.delay_max, a.doppler, not a.no_keep_hz)
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w") as f:
            f.write(text)
        return 0

    fs, cpi_in = recording_info(a.rec_dir)
    files = frame_files(a.rec_dir)
    windows = plan_windows([t for t, _ in files], fs, cpi_in, a.cpi, a.stride)
    if a.cmd == "count":
        print(len(windows))
        return 0
    batch = windows[a.skip:a.skip + a.max if a.max else None]
    n = write_windows(files, batch, round(fs * cpi_in), round(fs * a.cpi), a.out_dir)
    print(f"{n} of {len(windows)} windows written to {a.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
